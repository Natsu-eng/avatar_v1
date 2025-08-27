## Structure du Projet
# Documentation du Projet HOLOKIA-AVATAR

Bienvenue dans la documentation du projet **HOLOKIA-AVATAR**, une application innovante combinant reconnaissance vocale (STT), synthèse vocale (TTS), génération de texte par IA (LLM) et streaming audio en temps réel. Ce projet est structuré en deux parties principales : un **backend** et un **frontend**, chacun avec des responsabilités spécifiques.

---

## Aperçu Général

- **Objectif** : Développer une plateforme interactive avec des avatars capables de communiquer en temps réel via la voix et le texte, en s'appuyant sur des technologies d'IA.
- **Technologies principales** :
  - **Backend** : Python, FastAPI, WebSocket, Faster-Whisper, TTS personnalisé.
  - **Frontend** : JavaScript, Vite, React, Tailwind CSS.
- **Équipe** : Holokia (contributions ouvertes)

---
```
## Structure du Projet
HOLOKIA-AVATAR/
├── Back-end/              # Backend du projet
│   ├── .env              # Variables d'environnement
│   ├── requirements.txt  # Dépendances Python
│   ├── start_services.py # Script de lancement des services
│   ├── tts_cache/        # Cache des fichiers audio TTS
│   ├── app/              # Application FastAPI
│   ├── env/              # Environnement virtuel Python
│   └── services/         # Services individuels (STT, TTS, LLM, streaming)
│       ├── live_stream_service.py
│       ├── llm_service.py
│       ├── stt_service.py
│       └── tts_service.py
├── frontend/             # Frontend du projet
│   ├── node_modules/     # Dépendances JavaScript (gérées par npm)
│   ├── public/           # Fichiers statiques
│   ├── src/              # Code source React
│   ├── wawa-lipsync/     # Module de synchronisation labiale
│   ├── .env              # Variables d'environnement frontend
│   ├── index.html        # Point d'entrée HTML
│   ├── package-lock.json # Verrouillage des dépendances
│   ├── package.json      # Configuration npm
│   ├── tailwind.config.js # Configuration Tailwind CSS
│   └── vite.config.js    # Configuration Vite
├── documentation.md      # Cette documentation
└── .gitignore            # Fichier d'ignorance Git
```
---
## Prérequis

### Pour le Backend
- **Python** : Version 3.10 ou supérieure.
- **Node.js** : Version 18 ou supérieure.

## 🔧 Installation

### 1. Cloner le dépôt

```bash
git clone https://github.com/HOLOKIATEAM/HOLOKIA-AVATAR.git
cd HOLOKIA-AVATAR
```

### 2. Ajouter le fichier `.env` dans le dossier `Back-end/app`

Exemple :

```ini
GROQ_API_KEY=your_groq_api_key_here
```

### 3. Lancement de l'application
#### Back-end
Créer un environnement virtuel et installer les bibliothèques
```bash
    cd Back-end
    python -m venv avatar
    avatar\Scripts\activate
    pip install -r requirements.txt
```
##### Pour lancer tous les services du Back-end
```bash
  python start_services.py
```
#### Front-end
```bash
  cd frontend
  npm install
  npm run dev 
```
Outils : Vite (préconfiguré dans vite.config.js)

Créez un fichier .env dans frontend/ pour les variables d'environnement suivants:
```
VITE_API_URL_LLM=http://localhost:5002/generate
VITE_API_URL_TTS=http://localhost:5000/generate-tts
VITE_API_URL_STT=http://localhost:5001/transcribe
VITE_WS_URL=ws://localhost:5003
```

# Fonctionnalités
**Backend**

**Reconnaissance vocale (STT)** :
Endpoint : POST /stt/transcribe
Envoie un fichier audio, retourne le texte transcrit.


**Synthèse vocale (TTS)** :

Endpoint : POST /tts/generate-tts
Envoie du texte, retourne un fichier audio.


**Génération de texte IA (LLM)** :

Endpoint : POST /llm/generate
Envoie un prompt, retourne une réponse générée.


**Streaming audio en temps réel** :

Endpoint : /live_stream/{user_id}
Permet la communication audio en temps réel.


**Health check** :

Endpoint : GET /health
Vérifie l'état du backend.



**Frontend**

Interface utilisateur : Interface React avec Tailwind CSS pour une mise en page responsive.
Synchronisation labiale : Module wawa-lipsync pour synchroniser les animations avec la parole.
Connexion WebSocket : Intégration avec le backend pour le streaming audio.


# Bonnes Pratiques
**Backend**

Utilisez l'environnement virtuel (env/) pour isoler les dépendances.
Protégez le fichier .env et ne le versionnez pas.
En production, restreignez les origines CORS dans app/main.py.

**Frontend**

Évitez de modifier node_modules/ manuellement.
Testez les changements avec npm run dev avant déploiement.

# Général

Documentez vos modifications dans le code.
Ajoutez des tests si nécessaire.
Respectez la structure du projet.


# Dépannage

Backend ne démarre pas : Vérifiez que toutes les dépendances sont installées et que .env est correctement configuré.
Connexion WebSocket échoue : Assurez-vous que les ports (ex. 8000, 5001-5003) ne sont pas bloqués par un pare-feu.
Frontend ne charge pas : Vérifiez que VITE_API_URL dans .env correspond à l'URL du backend.

---

##  Développeurs

- **Mamadou Dian Diallo** — IA / Big Data  
- **Sinaly Kanadjigui**   — Développeur IA / Machine Learning
- **Omar Hitar**          — Développeur Full Stack

---

##  Licence

Ce projet est sous licence **MIT**.
