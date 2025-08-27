import os
import logging
import json
import asyncio
import aiohttp # type: ignore
import tempfile
import wave
import audioop
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.websockets import WebSocketState
from fastapi.middleware.cors import CORSMiddleware
from typing import Dict, List, Set, Optional
import uvicorn

# Configuration du logger
logging.basicConfig(level=logging.DEBUG, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("live_stream_service")

# URLs des micro-services
STT_SERVICE_URL = "http://localhost:5001/transcribe"
LLM_SERVICE_URL = "http://localhost:5002/generate"
TTS_SERVICE_URL = "http://localhost:5000/generate-tts"

# Paramètres audio
SAMPLE_RATE = 16000
CHANNELS = 1
SAMPLE_WIDTH = 2
SILENCE_THRESHOLD = 1000
SILENCE_DURATION = 1.0
MIN_AUDIO_DURATION = 0.75

app = FastAPI()

# CORS
origins = ["http://localhost:5173", "http://127.0.0.1:5173"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Gestion des salles et participants
rooms: Dict[str, List[WebSocket]] = {}
participants_lang: Dict[str, str] = {}

async def call_stt(audio_bytes: bytes, lang: Optional[str] = None) -> tuple[str, Optional[str]]:
    """Appelle le service STT avec filtrage des audios inutiles."""
    if not audio_bytes:
        logger.debug("[STT] Audio vide, skip")
        return "", None

    duration = len(audio_bytes) / (SAMPLE_RATE * SAMPLE_WIDTH * CHANNELS)
    if duration < MIN_AUDIO_DURATION:
        logger.debug(f"[STT] Audio trop court ({duration:.2f}s), skip")
        return "", None

    try:
        rms_global = audioop.rms(audio_bytes, SAMPLE_WIDTH)
        logger.debug(f"[STT] RMS global: {rms_global}")
        if rms_global < SILENCE_THRESHOLD:
            logger.debug(f"[STT] Audio silencieux (RMS={rms_global}), skip")
            return "", None
    except Exception as e:
        logger.warning(f"[STT] Erreur RMS global: {e}")
        return "", None

    tmp_path = None
    file_handle = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".wav") as tmpfile:
            with wave.open(tmpfile.name, "wb") as wf:
                wf.setnchannels(CHANNELS)
                wf.setsampwidth(SAMPLE_WIDTH)
                wf.setframerate(SAMPLE_RATE)
                wf.writeframes(audio_bytes)
            tmp_path = tmpfile.name

        form = aiohttp.FormData()
        file_handle = open(tmp_path, "rb")
        form.add_field("file", file_handle, filename="audio.wav", content_type="audio/wav")
        if lang:
            form.add_field("language", lang)

        async with aiohttp.ClientSession() as session:
            async with session.post(STT_SERVICE_URL, data=form) as resp:
                if resp.status != 200:
                    text = await resp.text()
                    raise RuntimeError(f"STT service error {resp.status}: {text}")
                result = await resp.json()
                return result.get("transcript", ""), result.get("lang")
    except Exception as e:
        logger.error(f"[STT] Erreur: {e}", exc_info=True)
        return "", None
    finally:
        if file_handle:
            file_handle.close()
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except PermissionError:
                logger.warning(f"Impossible de supprimer {tmp_path}")

async def call_llm(prompt: str, lang: str) -> str:
    """Appelle le service LLM."""
    logger.debug(f"[LLM] Appel avec prompt: {prompt}, lang: {lang}")
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(LLM_SERVICE_URL, json={"text": prompt}) as resp:
                if resp.status != 200:
                    text = await resp.text()
                    raise RuntimeError(f"LLM service error {resp.status}: {text}")
                result = await resp.json()
                response = result.get("response", "")
                logger.info(f"[LLM] Réponse: {response}")
                return response
    except Exception as e:
        logger.error(f"[LLM] Erreur: {e}", exc_info=True)
        return ""

async def call_tts(text: str, lang: str) -> bytes:
    """Appelle le service TTS."""
    logger.debug(f"[TTS] Appel avec texte: {text}, lang: {lang}")
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(TTS_SERVICE_URL, json={"text": text, "lang": lang}) as resp:
                if resp.status != 200:
                    text_resp = await resp.text()
                    raise RuntimeError(f"TTS service error {resp.status}: {text_resp}")
                result = await resp.json()
                audio_url = result.get("url")
                if not audio_url:
                    raise RuntimeError("TTS no URL")
                async with session.get(audio_url) as audio_resp:
                    if audio_resp.status != 200:
                        raise RuntimeError(f"TTS file fetch error {audio_resp.status}")
                    audio_data = await audio_resp.read()
                    logger.info(f"[TTS] Audio généré, taille: {len(audio_data)} bytes")
                    return audio_data
    except Exception as e:
        logger.error(f"[TTS] Erreur: {e}", exc_info=True)
        return b""

async def broadcast(room_id: str, message, sender: WebSocket = None):
    """Diffuse message à la salle, sauf au sender."""
    for ws in rooms.get(room_id, []):
        if ws != sender and ws.application_state == WebSocketState.CONNECTED:
            try:
                if isinstance(message, bytes):
                    await ws.send_bytes(message)
                else:
                    await ws.send_text(message)
            except Exception:
                rooms[room_id].remove(ws) if ws in rooms.get(room_id, []) else None

async def handle_response(transcript: str, lang: str, ws: WebSocket, room_id: str):
    """Traite transcript -> LLM -> TTS -> envoie texte/audio."""
    if not transcript.strip():
        logger.debug("[Handle Response] Transcript vide, skip")
        return

    logger.debug(f"[Handle Response] Traitement transcript: {transcript}, lang: {lang}")
    try:
        if ws.application_state != WebSocketState.CONNECTED:
            logger.debug(f"[Handle Response] Connexion fermée ({room_id})")
            return

        llm_response = await call_llm(transcript, lang)
        if not llm_response:
            logger.debug("[Handle Response] Pas de réponse LLM")
            return

        logger.debug(f"[Handle Response] Envoi réponse texte: {llm_response}")
        if ws.application_state == WebSocketState.CONNECTED:
            await ws.send_text(f"Système: {llm_response}")

        audio_bytes = await call_tts(llm_response, lang)
        if audio_bytes and ws.application_state == WebSocketState.CONNECTED:
            logger.debug(f"[Handle Response] Envoi audio, taille: {len(audio_bytes)} bytes")
            await ws.send_bytes(audio_bytes)
            await broadcast(room_id, audio_bytes, sender=ws)

    except asyncio.CancelledError:
        logger.debug("[Handle Response] Tâche annulée")
    except Exception as e:
        logger.error(f"[Handle Response] Erreur: {e}", exc_info=True)

def is_silence(audio_chunk: bytes) -> bool:
    """Vérifie si chunk est silence via RMS."""
    if not audio_chunk or len(audio_chunk) < SAMPLE_WIDTH * 2:
        return True
    if len(audio_chunk) % SAMPLE_WIDTH != 0:
        audio_chunk = audio_chunk[:-(len(audio_chunk) % SAMPLE_WIDTH)]
    try:
        rms = audioop.rms(audio_chunk, SAMPLE_WIDTH)
        logger.debug(f"[is_silence] RMS={rms}")
        return rms < SILENCE_THRESHOLD
    except Exception as e:
        logger.warning(f"[is_silence] Erreur RMS: {e}")
        return True

@app.websocket("/live_stream/{user_id}")
async def websocket_endpoint(ws: WebSocket, user_id: str, lang: Optional[str] = None, room_id: str = "default"):
    """Gère connexion WebSocket pour stream audio."""
    await ws.accept()
    logger.info(f"[Live] Connecté: {user_id} (lang={lang or 'auto'}, room={room_id})")

    if room_id not in rooms:
        rooms[room_id] = []
    rooms[room_id].append(ws)
    participants_lang[user_id] = lang or "auto"

    buffer = bytearray()
    silent_counter = 0.0
    tasks: Set[asyncio.Task] = set()
    ping_task = None

    try:
        async def send_ping():
            while ws.application_state == WebSocketState.CONNECTED:
                await asyncio.sleep(30)
                await ws.send_text(json.dumps({"type": "ping"}))

        ping_task = asyncio.create_task(send_ping())

        while True:
            try:
                message = await asyncio.wait_for(ws.receive(), timeout=60)
            except asyncio.TimeoutError:
                logger.warning(f"[Live] Timeout WS pour {user_id}")
                break
            except WebSocketDisconnect as e:
                logger.info(f"[Live] Disconnect ({e.code}) pour {user_id}")
                break
            except RuntimeError as e:
                logger.info(f"[Live] Receive error: {e}")
                break
            except Exception as e:
                logger.warning(f"[Live] ws.receive error: {e}")
                break

            if "bytes" in message:
                chunk = message["bytes"]
                if not chunk:
                    continue

                if len(chunk) % SAMPLE_WIDTH != 0:
                    chunk = chunk[:-(len(chunk) % SAMPLE_WIDTH)]
                    logger.debug(f"[Live] Chunk aligné ({len(chunk)} bytes)")

                buffer.extend(chunk)
                frames = len(chunk) / SAMPLE_WIDTH
                time_delta = frames / SAMPLE_RATE

                if is_silence(chunk):
                    silent_counter += time_delta
                else:
                    silent_counter = 0.0

                if silent_counter >= SILENCE_DURATION and buffer:
                    audio_snapshot = bytes(buffer)
                    buffer.clear()
                    silent_counter = 0.0

                    transcript, detected_lang = await call_stt(audio_snapshot, lang)
                    if transcript.strip():
                        effective_lang = detected_lang or lang or "fr"
                        logger.info(f"[STT] {user_id}: {transcript} (lang={effective_lang})")
                        await broadcast(room_id, f"{user_id}({effective_lang}): {transcript}", sender=ws)
                        t = asyncio.create_task(handle_response(transcript, effective_lang, ws, room_id))
                        tasks.add(t)
                        t.add_done_callback(tasks.discard)

            elif "text" in message:
                try:
                    data = json.loads(message["text"])
                    ttype = data.get("type")
                    if ttype == "start":
                        logger.info(f"[Live] Début stream: {user_id}")
                    elif ttype == "ping":
                        logger.debug(f"[Live] Ping de {user_id}")
                        if ws.application_state == WebSocketState.CONNECTED:
                            await ws.send_text(json.dumps({"type": "pong"}))
                    elif ttype == "stop":
                        logger.info(f"[Live] Arrêt stream: {user_id}")
                        if buffer:
                            snapshot = bytes(buffer)
                            buffer.clear()
                            transcript, detected_lang = await call_stt(snapshot, lang)
                            if transcript.strip():
                                effective_lang = detected_lang or lang or "fr"
                                logger.info(f"[STT] (final) {user_id}: {transcript} (lang={effective_lang})")
                                await broadcast(room_id, f"{user_id}({effective_lang}): {transcript}", sender=ws)
                                t = asyncio.create_task(handle_response(transcript, effective_lang, ws, room_id))
                                tasks.add(t)
                                t.add_done_callback(tasks.discard)
                        # Attendre toutes les tâches avant de fermer
                        await asyncio.gather(*tasks, return_exceptions=True)
                        if ws.application_state == WebSocketState.CONNECTED:
                            await ws.send_text(json.dumps({"type": "stopped"}))
                            await ws.close()
                        return
                    else:
                        logger.warning(f"[Live] Type inconnu: {ttype}")
                except json.JSONDecodeError:
                    logger.error(f"[Live] JSON invalide: {message['text']}")

    except Exception as e:
        logger.error(f"[Live] Erreur générale: {e}", exc_info=True)
    finally:
        if ping_task:
            ping_task.cancel()
        for t in list(tasks):
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        rooms[room_id].remove(ws) if ws in rooms.get(room_id, []) else None
        participants_lang.pop(user_id, None)
        buffer.clear()
        logger.info(f"[Live] Cleanup: {user_id}")

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=5003, ws_ping_interval=20, ws_ping_timeout=120)