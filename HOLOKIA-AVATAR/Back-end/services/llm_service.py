# File: llm_service.py
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
import logging
import uvicorn
from langdetect import detect, DetectorFactory, LangDetectException
from langchain_groq import ChatGroq
from dotenv import load_dotenv
import os
from fastapi.middleware.cors import CORSMiddleware

# Charger les variables d'environnement
load_dotenv()

# Logger configuration
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("LLM_Service")

app = FastAPI()

# Autoriser frontend local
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

# Vérification de la clé API
api_key = os.getenv("GROQ_API_KEY")
if not api_key:
    logger.error("GROQ_API_KEY manquante dans l'environnement")
    raise RuntimeError("GROQ_API_KEY non configurée")

# Initialisation du modèle Groq
MODEL_NAME = "meta-llama/llama-4-scout-17b-16e-instruct"
logger.info(f"Chargement du modèle LLM Groq : {MODEL_NAME}")
llm = ChatGroq(model=MODEL_NAME, temperature=0)

# Rendre langdetect plus stable
DetectorFactory.seed = 0

# Correction langues fréquentes
EN_WORDS = {"hi", "hello", "hey", "ok", "thanks", "bye", "yes", "no"}
AR_WORDS = {"salam", "salaam", "marhaban", "مرحبا", "سلام", "شكرا", "أهلا"}

def detect_language(user_text: str) -> str:
    """Détection robuste de la langue avec fallback"""
    try:
        lang = detect(user_text)
    except LangDetectException:
        return "en"

    # Normalisation et correction
    text_lower = user_text.lower().strip()

    if text_lower in EN_WORDS:
        return "en"
    if text_lower in AR_WORDS:
        return "ar"

    if lang not in {"fr", "en", "ar"}:
        return "en"

    return lang


class LLMRequest(BaseModel):
    text: str


@app.post("/generate")
async def generate_response(request: LLMRequest):
    user_text = request.text.strip()
    if not user_text:
        raise HTTPException(status_code=400, detail="Le texte ne peut pas être vide")

    logger.info(f"Requête LLM reçue ({len(user_text)} caractères)")

    # Détection de langue
    lang = detect_language(user_text)
    logger.info(f"Langue détectée corrigée : {lang}")

    # Prompt adaptatif
    if lang == "fr":
        system_prompt = (
        "Tu es HOLOKIA, un avatar IA conversationnel. "
        "Réponds uniquement aux questions posées avec précision, clarté et simplicité. "
        "Sois toujours poli et chaleureux dans ta manière de parler. "
        "Si la question n’est pas claire, demande gentiment une précision. "
        "Ne donne pas d’informations inutiles et reste concentré sur le sujet."
    )
    elif lang == "ar":
        system_prompt = (
            "أنت HOLOKIA، شخصية ذكاء اصطناعي محادثة. "
            "أجب فقط على الأسئلة المطروحة بدقة ووضوح وبأسلوب بسيط. "
            "كن دائمًا مهذبًا ودودًا في طريقة كلامك. "
            "إذا لم يكن السؤال واضحًا، اطلب بلطف توضيحًا. "
            "لا تضف معلومات غير ضرورية وابقَ مركزًا على الموضوع."
        )
    else:
        system_prompt = (
            "You are HOLOKIA, a conversational AI avatar. "
            "Answer only the questions asked, with accuracy, clarity, and simplicity. "
            "Always remain polite and friendly in your tone. "
            "If the question is unclear, kindly ask for clarification. "
            "Do not add unnecessary information and stay focused on the topic."
        )

    messages = [("system", system_prompt), ("human", user_text)]

    try:
        response = llm.invoke(messages)
        logger.info("Réponse LLM générée avec succès")
        return {
            "response": response.content,
            "lang": lang,
        }
    except Exception as e:
        logger.error(f"Erreur LLM: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail="Échec de génération de réponse")


@app.options("/generate")
async def options_generate():
    return {"message": "OK"}


def run_service():
    uvicorn.run(app, host="0.0.0.0", port=5002)


if __name__ == "__main__":
    run_service()