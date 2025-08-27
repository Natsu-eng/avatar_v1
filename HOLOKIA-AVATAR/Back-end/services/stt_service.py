from fastapi import FastAPI, UploadFile, File, HTTPException
import logging
import os
import uvicorn
from faster_whisper import WhisperModel
from tempfile import NamedTemporaryFile
from fastapi.middleware.cors import CORSMiddleware
from pydub import AudioSegment

# Configuration du logger
logging.basicConfig(level=logging.DEBUG, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("STT_Service")

# Initialisation FastAPI
app = FastAPI()

# CORS pour frontend local
origins = ["http://localhost:5173", "http://127.0.0.1:5173"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Paramètres
MODEL_SIZE = "small"  # Léger et rapide
MIN_AUDIO_SIZE = 1024  # Bytes (~0.03s à 16kHz)
MIN_AUDIO_DURATION = 0.75  # Sec min pour traitement
SAMPLE_RATE = 16000  # Hz, 16-bit mono

# Initialisation du modèle Whisper
logger.info(f"Chargement du modèle Faster-Whisper ({MODEL_SIZE})")
model = WhisperModel(MODEL_SIZE, device="cpu", compute_type="int8")

@app.post("/transcribe")
async def transcribe_audio(file: UploadFile = File(...), language: str = None):
    """
    Transcrit un fichier audio en texte avec Faster-Whisper.
    - file: Audio (WAV, MP3, M4A, WebM, etc.)
    - language: Langue cible (optionnel: en, ar, fr, etc.), sinon autodétection
    """
    logger.info(f"Fichier reçu: filename={file.filename}, content_type={file.content_type}")

    temp_audio_path = None
    try:
        # Sauvegarde temporaire
        suffix = os.path.splitext(file.filename)[1].lower()
        content = await file.read()
        if len(content) < MIN_AUDIO_SIZE:
            logger.debug(f"Audio trop petit ({len(content)} bytes), skip")
            return {"transcript": "", "lang": language or "unknown", "status": "skipped"}

        with NamedTemporaryFile(delete=False, suffix=suffix) as temp_audio:
            temp_audio.write(content)
            temp_audio_path = temp_audio.name

        # Vérification durée
        duration = os.path.getsize(temp_audio_path) / (SAMPLE_RATE * 2)  # 16kHz, 16-bit mono
        logger.info(f"Processing audio, duration: {duration:.3f}s")
        if duration < MIN_AUDIO_DURATION:
            logger.debug(f"Audio trop court ({duration:.3f}s), skip")
            return {"transcript": "", "lang": language or "unknown", "status": "skipped"}

        # Conversion si non supporté
        supported_formats = [".wav", ".mp3", ".m4a", ".webm"]
        wav_path = temp_audio_path
        if suffix != ".wav":
            try:
                audio = AudioSegment.from_file(temp_audio_path)
                with NamedTemporaryFile(delete=False, suffix=".wav") as wav_fd:
                    audio.export(wav_fd.name, format="wav")
                    wav_path = wav_fd.name
                logger.info(f"Converti en WAV: {wav_path}")
            except Exception as e:
                logger.error(f"Erreur conversion WAV: {e}")
                raise HTTPException(status_code=400, detail="Erreur conversion audio")

        # Transcription
        segments, info = model.transcribe(wav_path, language=language if language else None)
        transcript = " ".join([s.text.strip() for s in segments if s.text.strip()])

        detected_lang = language or info.language
        logger.info(f"Langue: {detected_lang}, Transcript: '{transcript}'")

        return {
            "transcript": transcript,
            "lang": detected_lang,
            "status": "success" if transcript else "empty"
        }

    except Exception as e:
        logger.error(f"Échec transcription: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Erreur STT")

    finally:
        # Nettoyage fichiers temporaires
        try:
            if temp_audio_path and os.path.exists(temp_audio_path):
                os.unlink(temp_audio_path)
            if "wav_path" in locals() and wav_path != temp_audio_path and os.path.exists(wav_path):
                os.unlink(wav_path)
        except Exception as e:
            logger.warning(f"Erreur nettoyage fichiers: {e}")

def run_service():
    """Lance le service STT."""
    uvicorn.run(app, host="0.0.0.0", port=5001)

if __name__ == "__main__":
    run_service()