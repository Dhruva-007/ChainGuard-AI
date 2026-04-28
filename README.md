# ChainGuard AI --- Supply Chain Immune System

A real-time supply chain disruption intelligence platform that detects
threats from live news, simulates cascade impacts across a global
logistics network, and generates AI-driven response strategies.

------------------------------------------------------------------------

## 🚀 Live Demo

-   Frontend:
    https://chainguard-frontend-900016941597.us-central1.run.app
-   Backend API:
    https://chainguard-backend-900016941597.us-central1.run.app/docs

------------------------------------------------------------------------

## 🏗️ Architecture

-   **Frontend:** Next.js 14 + TypeScript + deck.gl\
-   **Backend:** FastAPI (Python 3.12) on Google Cloud Run\
-   **AI Services:** Vertex AI Gemini 2.5 Flash + Cloud NLP +
    Translation API\
-   **Database:** Google Cloud Firestore

------------------------------------------------------------------------

## ⚙️ Setup

### 🔧 Backend Setup

``` bash
cd backend
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
# Fill in .env with your values
uvicorn main:app --reload --port 8000
```

------------------------------------------------------------------------

### 💻 Frontend Setup

``` bash
cd frontend
npm install
cp .env.example .env.local
# Fill in .env.local with your values
npm run dev
```

------------------------------------------------------------------------

## 🔐 Environment Variables

Refer to the following files for required variables:

-   `backend/.env.example`
-   `frontend/.env.example`

------------------------------------------------------------------------

## 📌 Features

-   Real-time disruption detection from global news sources\
-   Cascade simulation across supply chain networks\
-   AI-powered decision support and recommendations\
-   Interactive 3D global visualization\
-   Multi-language support

------------------------------------------------------------------------

## 📈 Future Scope

-   Graph Neural Network (GNN) based predictions\
-   Reinforcement learning for automated decision-making\
-   IoT integration for real-time shipment monitoring\
-   Satellite-based disruption prediction

------------------------------------------------------------------------

## 📎 Links

-   GitHub Repository: *Add your link here*\
-   Demo Video: *Add your link here*\
-   Live MVP:
    https://chainguard-frontend-900016941597.us-central1.run.app\
-   API Docs:
    https://chainguard-backend-900016941597.us-central1.run.app/docs

------------------------------------------------------------------------

## 🧠 Concept

ChainGuard AI models supply chains as a **digital immune system**,
capable of detecting threats, analyzing their spread, and autonomously
recommending mitigation strategies.

------------------------------------------------------------------------

## 👨‍💻 Team

-   **Team Name:** NeuroSupply Labs\
-   **Team Lead:** Ghantasala Dhruvann
