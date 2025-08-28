from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
import logging
import uvicorn
from langdetect import detect, DetectorFactory, LangDetectException
from langchain_groq import ChatGroq
from dotenv import load_dotenv
import os
from fastapi.middleware.cors import CORSMiddleware
from typing import List, Dict

# Charger les variables d'environnement
load_dotenv()

# Logger configuration
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("LLM_Service")

app = FastAPI()

# Autoriser frontend local
origins = ["http://localhost:5173", "http://127.0.0.1:5173"]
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

# Stockage de l'historique par user_id
user_histories: Dict[str, List[Dict[str, str]]] = {}

def detect_language(user_text: str) -> str:
    """Détection robuste de la langue avec fallback."""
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
    user_id: str  # Ajouté pour identifier l'utilisateur
    history: List[Dict[str, str]] = []  # Historique optionnel: [{"role": "user|assistant", "content": "..."}]

@app.post("/generate")
async def generate_response(request: LLMRequest):
    """Génère une réponse avec le modèle Groq, en tenant compte de l’historique."""
    user_text = request.text.strip()
    user_id = request.user_id
    if not user_text:
        raise HTTPException(status_code=400, detail="Le texte ne peut pas être vide")
    if not user_id:
        raise HTTPException(status_code=400, detail="L'identifiant utilisateur est requis")

    # Détection de langue sur le texte utilisateur
    lang = detect_language(user_text)
    logger.info(f"Requête LLM reçue ({len(user_text)} caractères), langue: {lang}, user_id: {user_id}")

    # Prompt adaptatif par langue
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

    # Utiliser l'historique fourni ou celui stocké pour l'utilisateur
    history = request.history if request.history else user_histories.get(user_id, [])
    # Ajouter le texte utilisateur à l'historique
    history.append({"role": "user", "content": user_text})
    
    # Construire les messages avec l’historique
    messages = [("system", system_prompt)] + [
        (msg["role"], msg["content"]) for msg in history[-3:]  # Limiter à 3 derniers messages
    ]

    # Valider la longueur du prompt
    total_length = sum(len(msg[1]) for msg in messages)
    if total_length > 4000:  # Limite arbitraire pour éviter les erreurs du modèle
        logger.warning(f"Prompt trop long ({total_length} caractères), truncation")
        messages = [("system", system_prompt)] + messages[-2:]  # Garder system + 2 derniers messages

    logger.debug(f"Prompt envoyé au LLM: {messages}")

    try:
        response = llm.invoke(messages)
        response_text = response.content.strip()
        # Ajouter la réponse à l'historique
        history.append({"role": "assistant", "content": response_text})
        # Mettre à jour l'historique de l'utilisateur
        user_histories[user_id] = history[-5:]  # Limiter à 5 messages pour éviter une croissance infinie
        logger.info("Réponse LLM générée avec succès")
        return {
            "response": response_text,
            "lang": lang,
            "history": user_histories[user_id]  # Retourner l'historique mis à jour
        }
    except Exception as e:
        logger.error(f"Erreur LLM: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail="Échec de génération de réponse")

@app.get("/health")
async def health_check():
    """Vérifie l’état du service."""
    return {"status": "ok", "service": "llm"}

@app.options("/generate")
async def options_generate():
    return {"message": "OK"}

def run_service():
    uvicorn.run(app, host="0.0.0.0", port=5002)

if __name__ == "__main__":
    run_service()