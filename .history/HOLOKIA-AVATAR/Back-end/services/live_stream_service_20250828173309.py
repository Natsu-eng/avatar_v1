import os
import logging
import json
import asyncio
import aiohttp  # type: ignore
import tempfile
import wave
import audioop
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.websockets import WebSocketState
from fastapi.middleware.cors import CORSMiddleware
from typing import Dict, List, Optional, TypedDict
import uvicorn
from langgraph.graph import StateGraph, END, START
from tenacity import retry, stop_after_attempt, wait_exponential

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
MIN_AUDIO_DURATION = 1.0
MAX_CONNECTIONS_PER_ROOM = 100  # Limite de connexions par salle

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
user_histories: Dict[str, List[Dict[str, str]]] = {}  # Historique persistant par user_id

# État du graphe LangGraph
class ChatState(TypedDict):
    audio_bytes: bytes
    transcript: str
    lang: Optional[str]
    llm_response: str
    audio_response: bytes
    user_id: str
    room_id: str
    history: List[Dict[str, str]]  # Historique: [{"role": "user|assistant", "content": "..."}]

async def safe_delete_file(file_path: str, max_attempts: int = 3, delay: float = 0.1) -> None:
    """Supprime un fichier avec retry en cas de PermissionError."""
    for attempt in range(max_attempts):
        try:
            if os.path.exists(file_path):
                os.unlink(file_path)
                logger.debug(f"Fichier supprimé: {file_path}")
            return
        except PermissionError as e:
            logger.warning(f"Tentative {attempt + 1}/{max_attempts} de suppression de {file_path} échouée: {e}")
            if attempt < max_attempts - 1:
                await asyncio.sleep(delay)
        except Exception as e:
            logger.error(f"Erreur lors de la suppression de {file_path}: {e}")
            return
    logger.error(f"Échec de la suppression de {file_path} après {max_attempts} tentatives")

# Nœuds du graphe avec retry
@retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=10))
async def transcribe_node(state: ChatState) -> ChatState:
    """Appelle le service STT pour transcrire l’audio avec retry."""
    audio_bytes = state.get("audio_bytes", b"")
    if not audio_bytes:
        logger.debug("[STT] Audio vide, skip")
        return {"transcript": "", "lang": state.get("lang", "fr")}

    duration = len(audio_bytes) / (SAMPLE_RATE * SAMPLE_WIDTH * CHANNELS)
    if duration < MIN_AUDIO_DURATION:
        logger.debug(f"[STT] Audio trop court ({duration:.2f}s), skip")
        return {"transcript": "", "lang": state.get("lang", "fr")}

    try:
        rms_global = audioop.rms(audio_bytes, SAMPLE_WIDTH)
        logger.debug(f"[STT] RMS global: {rms_global}")
        if rms_global < SILENCE_THRESHOLD:
            logger.debug(f"[STT] Audio silencieux (RMS={rms_global}), skip")
            return {"transcript": "", "lang": state.get("lang", "fr")}
    except Exception as e:
        logger.warning(f"[STT] Erreur RMS global: {e}")
        return {"transcript": "", "lang": state.get("lang", "fr")}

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
        if state.get("lang"):
            form.add_field("language", state["lang"])

        async with aiohttp.ClientSession() as session:
            async with session.post(STT_SERVICE_URL, data=form) as resp:
                if resp.status != 200:
                    text = await resp.text()
                    raise RuntimeError(f"STT service error {resp.status}: {text}")
                result = await resp.json()
                transcript = result.get("transcript", "")
                lang = result.get("lang", state.get("lang", "fr"))
                if transcript.strip():
                    history = state.get("history", [])
                    history.append({"role": "user", "content": transcript})
                    return {"transcript": transcript, "lang": lang, "history": history}
                return {"transcript": "", "lang": lang}
    except Exception as e:
        logger.error(f"[STT] Erreur: {e}", exc_info=True)
        raise  # Laisser tenacity gérer le retry
    finally:
        if file_handle:
            file_handle.close()
        if tmp_path:
            await safe_delete_file(tmp_path)

@retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=10))
async def llm_node(state: ChatState) -> ChatState:
    """Appelle le service LLM avec le transcript et l’historique."""
    transcript = state.get("transcript", "")
    user_id = state.get("user_id", "")
    if not transcript.strip():
        logger.debug("[LLM] Transcript vide, skip")
        return {"llm_response": ""}

    # Construire le prompt avec l’historique
    history = state.get("history", [])
    logger.debug(f"[LLM] Historique envoyé: {history}")
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(
                LLM_SERVICE_URL,
                json={
                    "text": transcript,
                    "user_id": user_id,
                    "history": history[-3:]
                }
            ) as resp:
                if resp.status != 200:
                    text = await resp.text()
                    raise RuntimeError(f"LLM service error {resp.status}: {text}")
                result = await resp.json()
                response = result.get("response", "")
                new_history = result.get("history", history)
                if response.strip():
                    logger.info(f"[LLM] Réponse: {response}")
                    return {"llm_response": response, "history": new_history}
                return {"llm_response": ""}
    except Exception as e:
        logger.error(f"[LLM] Erreur: {e}", exc_info=True)
        raise  # Laisser tenacity gérer le retry

@retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=10))
async def tts_node(state: ChatState) -> ChatState:
    """Appelle le service TTS pour générer l’audio."""
    llm_response = state.get("llm_response", "")
    if not llm_response.strip():
        logger.debug("[TTS] Pas de réponse LLM, skip")
        return {"audio_response": b""}

    logger.debug(f"[TTS] Appel avec texte: {llm_response}, lang: {state['lang']}")
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(TTS_SERVICE_URL, json={"text": llm_response, "lang": state["lang"]}) as resp:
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
                    return {"audio_response": audio_data}
    except Exception as e:
        logger.error(f"[TTS] Erreur: {e}", exc_info=True)
        raise  # Laisser tenacity gérer le retry

# Construiction du graphe LangGraph
workflow = StateGraph(ChatState)
workflow.add_node("transcribe", transcribe_node)
workflow.add_node("llm", llm_node)
workflow.add_node("tts", tts_node)
workflow.add_edge(START, "transcribe")
workflow.add_edge("transcribe", "llm")
workflow.add_edge("llm", "tts")
workflow.add_edge("tts", END)
graph = workflow.compile()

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
    """Gère connexion WebSocket pour stream audio avec LangGraph."""
    await ws.accept()
    logger.info(f"[Live] Connecté: {user_id} (lang={lang or 'auto'}, room={room_id})")

    if room_id not in rooms:
        rooms[room_id] = []
    if len(rooms[room_id]) >= MAX_CONNECTIONS_PER_ROOM:
        logger.warning(f"[Live] Limite de connexions atteinte pour la salle {room_id}")
        await ws.close(code=1000, reason="Salle pleine")
        return
    rooms[room_id].append(ws)
    participants_lang[user_id] = lang or "auto"

    # Initialise l'historique pour cet utilisateur s'il n'existe pas
    if user_id not in user_histories:
        user_histories[user_id] = []
    history = user_histories[user_id]

    buffer = bytearray()
    silent_counter = 0.0

    try:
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

                    # Exécute le graphe LangGraph
                    state = {
                        "audio_bytes": audio_snapshot,
                        "user_id": user_id,
                        "room_id": room_id,
                        "lang": lang or "fr",
                        "history": history,
                        "transcript": "",
                        "llm_response": "",
                        "audio_response": b""
                    }
                    try:
                        result = await graph.ainvoke(state)
                    except Exception as e:
                        logger.error(f"[Live] Erreur lors de l'exécution du graphe: {e}", exc_info=True)
                        if ws.application_state == WebSocketState.CONNECTED:
                            await ws.send_text(json.dumps({"type": "error", "message": "Désolé, une erreur s'est produite, veuillez réessayer."}))
                        break

                    # Mettre à jour l'historique global
                    history = result.get("history", history)
                    user_histories[user_id] = history

                    # Envoie les résultats au user et à la salle
                    if result["transcript"].strip():
                        effective_lang = result["lang"] or lang or "fr"
                        logger.info(f"[STT] {user_id}: {result['transcript']} (lang={effective_lang})")
                        await broadcast(room_id, f"{user_id}({effective_lang}): {result['transcript']}", sender=ws)
                    if result["llm_response"].strip():
                        logger.debug(f"[Handle Response] Envoi réponse texte: {result['llm_response']}")
                        await ws.send_text(f"Système: {result['llm_response']}")
                    if result["audio_response"]:
                        logger.debug(f"[Handle Response] Envoi audio, taille: {len(result['audio_response'])} bytes")
                        await ws.send_bytes(result["audio_response"])
                        await broadcast(room_id, result["audio_response"], sender=ws)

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
                            state = {
                                "audio_bytes": bytes(buffer),
                                "user_id": user_id,
                                "room_id": room_id,
                                "lang": lang or "fr",
                                "history": history,
                                "transcript": "",
                                "llm_response": "",
                                "audio_response": b""
                            }
                            try:
                                result = await graph.ainvoke(state)
                            except Exception as e:
                                logger.error(f"[Live] Erreur lors de l'exécution du graphe (stop): {e}", exc_info=True)
                                if ws.application_state == WebSocketState.CONNECTED:
                                    await ws.send_text(json.dumps({"type": "error", "message": "Désolé, une erreur s'est produite, veuillez réessayer."}))
                                break
                            history = result.get("history", history)
                            user_histories[user_id] = history
                            if result["transcript"].strip():
                                effective_lang = result["lang"] or lang or "fr"
                                logger.info(f"[STT] (final) {user_id}: {result['transcript']} (lang={effective_lang})")
                                await broadcast(room_id, f"{user_id}({effective_lang}): {result['transcript']}", sender=ws)
                            if result["llm_response"].strip():
                                await ws.send_text(f"Système: {result['llm_response']}")
                            if result["audio_response"]:
                                await ws.send_bytes(result["audio_response"])
                                await broadcast(room_id, result["audio_response"], sender=ws)
                        if ws.application_state == WebSocketState.CONNECTED:
                            await ws.send_text(json.dumps({"type": "stopped"}))
                            await ws.close()
                        return
                    else:
                        logger.warning(f"[Live] Type inconnu: {ttype}")
                        if ws.application_state == WebSocketState.CONNECTED:
                            await ws.send_text(json.dumps({"type": "error", "message": "Désolé, une erreur s'est produite, veuillez réessayer."}))
                except json.JSONDecodeError:
                    logger.error(f"[Live] JSON invalide: {message['text']}")
                    if ws.application_state == WebSocketState.CONNECTED:
                        await ws.send_text(json.dumps({"type": "error", "message": "Désolé, une erreur s'est produite, veuillez réessayer."}))
                    break
    except Exception as e:
        logger.error(f"[Live] Erreur générale: {e}", exc_info=True)
        if ws.application_state == WebSocketState.CONNECTED:
            try:
                await ws.send_text(json.dumps({"type": "error", "message": "Désolé, une erreur s'est produite, veuillez réessayer."}))
            except Exception as send_error:
                logger.error(f"[Live] Erreur lors de l'envoi du message d'erreur: {send_error}")
    finally:
        rooms[room_id].remove(ws) if ws in rooms.get(room_id, []) else None
        participants_lang.pop(user_id, None)
        buffer.clear()
        logger.info(f"[Live] Cleanup: {user_id}")
        if ws.application_state == WebSocketState.CONNECTED:
            try:
                await ws.close()
            except Exception as close_error:
                logger.error(f"[Live] Erreur lors de la fermeture de la connexion: {close_error}")

@app.get("/health")
async def health_check():
    """Vérifie l’état du service."""
    return {"status": "ok", "service": "live_stream"}

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=5003, ws_ping_interval=20, ws_ping_timeout=120)