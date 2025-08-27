import os
import logging
from fastapi.websockets import WebSocketState
import uvicorn
import aiohttp # type: ignore
import tempfile
import wave
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from typing import Dict, List
import asyncio
import numpy as np
import audioop

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("live_stream_service")

# URLs des micro-services
STT_SERVICE_URL = "http://localhost:5001/transcribe"
LLM_SERVICE_URL = "http://localhost:5002/generate"
TTS_SERVICE_URL = "http://localhost:5000/generate-tts"

app = FastAPI()

# CORS
origins = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Gestion des salles & participants
rooms: Dict[str, List[WebSocket]] = {}
participants_lang: Dict[str, str] = {}

# Paramètres pour détection silence
SILENCE_THRESHOLD = 500   # amplitude moyenne en dessous = silence
SILENCE_DURATION = 0.5    # durée en sec pour considérer phrase terminée
SAMPLE_RATE = 16000       # Hz
CHANNELS = 1
SAMPLE_WIDTH = 2          # 16-bit

async def call_stt(audio_bytes: bytes, lang: str = None) -> str:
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
                return result.get("transcript", "")
    except Exception as e:
        logger.error(f"[STT] Erreur: {e}", exc_info=True)
        return ""
    finally:
        if file_handle:
            file_handle.close()
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except PermissionError:
                logger.warning(f"Impossible de supprimer {tmp_path} (verrouillé), tentative ignorée.")

async def call_llm(prompt: str, lang: str) -> str:
    try:
        async with aiohttp.ClientSession() as session:
            payload = {"text": prompt}
            async with session.post(LLM_SERVICE_URL, json=payload) as resp:
                if resp.status != 200:
                    text = await resp.text()
                    raise RuntimeError(f"LLM service error {resp.status}: {text}")
                result = await resp.json()
                return result.get("response", "")
    except Exception as e:
        logger.error(f"[LLM] Erreur: {e}", exc_info=True)
        return ""

async def call_tts(text: str, lang: str) -> bytes:
    try:
        async with aiohttp.ClientSession() as session:
            payload = {"text": text, "lang": lang}
            async with session.post(TTS_SERVICE_URL, json=payload) as resp:
                if resp.status != 200:
                    text_resp = await resp.text()
                    raise RuntimeError(f"TTS service error {resp.status}: {text_resp}")
                result = await resp.json()
                audio_url = result.get("url")
                async with session.get(audio_url) as audio_resp:
                    if audio_resp.status != 200:
                        raise RuntimeError(f"TTS file fetch error {audio_resp.status}")
                    return await audio_resp.read()
    except Exception as e:
        logger.error(f"[TTS] Erreur: {e}", exc_info=True)
        return b""

async def broadcast(room_id: str, message, sender: WebSocket = None):
    for ws in rooms.get(room_id, []):
        if ws != sender and ws.application_state == WebSocketState.CONNECTED:
            try:
                if isinstance(message, bytes):
                    await ws.send_bytes(message)
                else:
                    await ws.send_text(message)
            except Exception:
                pass

async def handle_response(transcript: str, lang: str, ws: WebSocket, room_id: str):
    try:
        # Vérifier immédiatement si la connexion est ouverte
        if ws.application_state != WebSocketState.CONNECTED:
            logger.info(f"[Handle Response] Connexion fermée pour {room_id}, abandon de la réponse")
            return
        llm_response = await call_llm(transcript, lang)
        if llm_response and ws.application_state == WebSocketState.CONNECTED:
            await ws.send_text(f"Système: {llm_response}")
            audio_bytes = await call_tts(llm_response, lang)
            if audio_bytes and ws.application_state == WebSocketState.CONNECTED:
                await ws.send_bytes(audio_bytes)
                await broadcast(room_id, audio_bytes, sender=ws)
    except Exception as e:
        logger.error(f"[Handle Response] Erreur: {e}", exc_info=True)

def is_silence(audio_chunk: bytes) -> bool:
    """Retourne True si le chunk audio est considéré comme silence."""
    rms = audioop.rms(audio_chunk, SAMPLE_WIDTH)
    return rms < SILENCE_THRESHOLD

@app.websocket("/live_stream/{user_id}")
async def websocket_endpoint(ws: WebSocket, user_id: str, lang: str = "fr", room_id: str = "default"):
    await ws.accept()
    logger.info(f"[Live] Participant {user_id} connecté (lang={lang}, room={room_id})")

    if room_id not in rooms:
        rooms[room_id] = []
    rooms[room_id].append(ws)
    participants_lang[user_id] = lang

    buffer = bytearray()
    silent_counter = 0
    tasks = []

    try:
        while True:
            message = await ws.receive()
            if "bytes" in message:
                chunk = message["bytes"]
                buffer.extend(chunk)

                if is_silence(chunk):
                    silent_counter += len(chunk) / (SAMPLE_RATE * SAMPLE_WIDTH)
                else:
                    silent_counter = 0

                if silent_counter >= SILENCE_DURATION and buffer:
                    transcript = await call_stt(buffer, lang)
                    buffer.clear()
                    silent_counter = 0

                    if transcript:
                        logger.info(f"[STT] {user_id}: {transcript}")
                        if ws.application_state == WebSocketState.CONNECTED:
                            await broadcast(room_id, f"{user_id} ({lang}): {transcript}", sender=ws)
                            task = asyncio.create_task(handle_response(transcript, lang, ws, room_id))
                            tasks.append(task)
            elif "text" in message:
                import json
                try:
                    data = json.loads(message["text"])
                    if data.get("type") == "start":
                        logger.info(f"[Live] Début de stream pour {user_id}")
                        
                    elif data.get("type") == "ping":
                        logger.debug(f"[Live] Ping reçu de {user_id}")
                        if ws.application_state == WebSocketState.CONNECTED:
                            await ws.send_text(json.dumps({"type": "pong"}))
                    
                    elif data.get("type") == "stop":
                        logger.info(f"[Live] Arrêt de stream pour {user_id}")
                        # Traiter le buffer restant si pas vide (optionnel)
                        if buffer:
                            transcript = await call_stt(bytes(buffer), lang)
                            buffer.clear()
                            if transcript and ws.application_state == WebSocketState.CONNECTED:
                                await broadcast(room_id, f"{user_id} ({lang}): {transcript}", sender=ws)
                                task = asyncio.create_task(handle_response(transcript, lang, ws, room_id))
                                tasks.append(task)

                        # Terminer proprement
                        for task in tasks:
                            task.cancel()
                        await asyncio.gather(*tasks, return_exceptions=True)
                        if ws.application_state == WebSocketState.CONNECTED:
                            await ws.close()
                        return

                except json.JSONDecodeError:
                    logger.error(f"[Live] Message JSON invalide de {user_id}: {message['text']}")
            else:
                logger.error(f"[Live] Type de message inconnu de {user_id}")

    except WebSocketDisconnect:
        logger.info(f"[Live] Participant {user_id} déconnecté")
    finally:
        # Attend que toutes les tâches soient terminées avant nettoyage
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if ws in rooms.get(room_id, []):
            rooms[room_id].remove(ws)
        participants_lang.pop(user_id, None)
        buffer.clear()
        silent_counter = 0

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=5003)
