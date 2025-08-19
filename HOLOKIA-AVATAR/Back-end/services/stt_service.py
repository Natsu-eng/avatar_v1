# File: stt_service.py
"""
Service STT (Speech-to-Text) basé sur Faster-Whisper.
Optimisé pour réduire la latence :
- Conversion en WAV uniquement si nécessaire
- Chargement du modèle en int8 (CPU-friendly)
- Nettoyage simplifié des fichiers temporaires
"""

from fastapi import FastAPI, UploadFile, File, HTTPException
import logging
import os
import uvicorn
from faster_whisper import WhisperModel
from tempfile import NamedTemporaryFile
from fastapi.middleware.cors import CORSMiddleware
from pydub import AudioSegment

# Logger configuration
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("STT_Service")

# Initialisation FastAPI
app = FastAPI()

# CORS pour frontend local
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

# Initialisation du modèle Whisper
MODEL_SIZE = "small"  # ou "base" si tu veux encore plus rapide
logger.info(f"Chargement du modèle Faster-Whisper ({MODEL_SIZE})")
# ⚡ int8 = plus rapide et moins gourmand sur CPU
model = WhisperModel(MODEL_SIZE, device="cpu", compute_type="int8")

@app.post("/transcribe")
async def transcribe_audio(file: UploadFile = File(...), language: str = None):
    """
    Transcrit un fichier audio en texte avec Faster-Whisper.
    - file: fichier audio (WAV, MP3, M4A, WebM, etc.)
    - language: langue cible forcée (optionnel), sinon autodétection
    """
    logger.info(f"Fichier reçu: filename={file.filename}, content_type={file.content_type}")

    temp_audio_path = None
    try:
        # Sauvegarde temporaire
        suffix = os.path.splitext(file.filename)[1].lower()
        with NamedTemporaryFile(delete=False, suffix=suffix) as temp_audio:
            temp_audio.write(await file.read())
            temp_audio_path = temp_audio.name

        # Formats supportés par Whisper → pas de conversion
        supported_formats = [".wav", ".mp3", ".m4a", ".webm"]
        wav_path = temp_audio_path

        if suffix not in supported_formats:
            try:
                audio = AudioSegment.from_file(temp_audio_path)
                with NamedTemporaryFile(delete=False, suffix=".wav") as wav_fd:
                    audio.export(wav_fd.name, format="wav")
                    wav_path = wav_fd.name
                logger.info(f"Conversion audio -> WAV effectuée ({wav_path})")
            except Exception as e:
                logger.error(f"Erreur conversion audio en WAV: {e}")
                raise HTTPException(status_code=400, detail="Erreur conversion audio en WAV")

        # Transcription avec Faster-Whisper
        segments, info = model.transcribe(wav_path, language=language)
        transcript_parts = []
        for segment in segments:
            if segment.text.strip():
                transcript_parts.append(segment.text.strip())
        transcript = " ".join(transcript_parts)

        detected_lang = language or getattr(info, "language", "unknown")
        logger.info(f"Langue détectée: {detected_lang}, Transcript: {transcript[:50]}...")

        return {
            "transcript": transcript,
            "lang": detected_lang,
            "status": "success"
        }

    except Exception as e:
        logger.error(f"Échec de la transcription: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Erreur de transcription STT")

    finally:
        # Nettoyage fichiers temporaires
        try:
            if temp_audio_path and os.path.exists(temp_audio_path):
                os.unlink(temp_audio_path)
            if "wav_path" in locals() and wav_path != temp_audio_path and os.path.exists(wav_path):
                os.unlink(wav_path)
        except Exception as cleanup_err:
            logger.warning(f"Erreur lors du nettoyage des fichiers temporaires: {cleanup_err}")

def run_service():
    uvicorn.run(app, host="0.0.0.0", port=5001)

if __name__ == "__main__":
    run_service()
