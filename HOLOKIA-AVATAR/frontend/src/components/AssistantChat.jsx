import React, { useState, useEffect, useRef } from "react";
import { FiSend, FiUser } from "react-icons/fi";
import { FaMicrophone, FaStop } from "react-icons/fa";
import { motion, AnimatePresence } from "framer-motion";
import { API_LLM, API_TTS, WS_URL } from "../config/api";

/**
 * AssistantChat
 * - Permet de chatter en texte ou en voix avec l'assistant
 * - Compatible avec un Avatar 3D (via onAudioGenerated)
 * - Affiche l'historique des messages
 */
export default function AssistantChat({ onAudioGenerated, audioRef }) {
  // ───────────── ÉTATS ─────────────
  const [messages, setMessages] = useState([]);        // Historique complet du chat
  const [inputText, setInputText] = useState("");      // Texte en cours de saisie
  const [isLoading, setIsLoading] = useState(false);   // Spinner pendant envoi texte
  const [recording, setRecording] = useState(false);   // Indique si on enregistre
  const [transcript, setTranscript] = useState("");    // Parole de l’utilisateur transcrite (non affichée)
  const [responseText, setResponseText] = useState(""); // Réponse partielle de l’assistant
  const [isProcessing, setIsProcessing] = useState(false); // Chargement pendant initialisation micro

  // ───────────── RÉFÉRENCES ─────────────
  const audioContextRef = useRef(null);   // Conserve AudioContext
  const mediaStreamRef = useRef(null);    // Conserve flux micro
  const wsRef = useRef(null);             // Conserve WebSocket
  const messagesEndRef = useRef(null);    // Auto-scroll vers bas du chat
  const sampleRateRef = useRef(16000);    // Pour compatibilité STT serveur

  // Auto-scroll vers le dernier message
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
    return () => stopRecording(); // Cleanup micro/WebSocket
  }, [messages]);

  // ───────────── ENVOI TEXTE ─────────────
  const sendMessage = async () => {
    const userMsg = inputText.trim();
    if (!userMsg || isLoading) return;

    setIsLoading(true);
    // Ajoute message utilisateur à l’historique
    setMessages(prev => [...prev, { sender: "user", text: userMsg, timestamp: new Date() }]);
    setInputText("");

    try {
      // 🔹 Appel LLM
      const llmResp = await fetch(API_LLM, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: userMsg })
      });
      const llmData = await llmResp.json();
      const assistantText = llmData?.response || "Je n'ai pas compris votre demande.";
      const lang = llmData?.lang || "fr";

      // Ajoute réponse assistant dans l’historique
      setMessages(prev => [...prev, { sender: "assistant", text: assistantText, timestamp: new Date() }]);

      // 🔹 Appel TTS
      const ttsResp = await fetch(API_TTS, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: assistantText, lang })
      });
      const ttsData = await ttsResp.json();
      const audioUrl = ttsData?.url;

      if (audioUrl) {
        // Notifie le parent (ex: Avatar 3D)
        onAudioGenerated?.(audioUrl);

        // Lecture immédiate via <audio> partagé
        if (audioRef?.current) {
          audioRef.current.src = audioUrl;
          audioRef.current.crossOrigin = "anonymous";
          try { await audioRef.current.play(); }
          catch(err) { console.error("Erreur lecture audio:", err); }
        }
      }
    } catch (err) {
      console.error("Erreur LLM/TTS:", err);
      setMessages(prev => [...prev, { sender: "assistant", text: "Erreur serveur.", timestamp: new Date() }]);
    } finally {
      setIsLoading(false);
    }
  };

  // Gestion touche "Entrée"
  const handleKeyDown = (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      sendMessage();
    }
  };

  // ───────────── ENREGISTREMENT AUDIO ─────────────
  const startRecording = async () => {
    try {
      setTranscript("");
      setResponseText("");
      setIsProcessing(true);

      // Crée un AudioContext avec SR = 16kHz
      const audioContext = new (window.AudioContext || window.webkitAudioContext)({ sampleRate: 16000 });
      audioContextRef.current = audioContext;
      sampleRateRef.current = 16000;

      // Demande accès au micro
      const stream = await navigator.mediaDevices.getUserMedia({ audio: { sampleRate: 16000, channelCount: 1 } });
      mediaStreamRef.current = stream;

      const source = audioContext.createMediaStreamSource(stream);
      await audioContext.audioWorklet.addModule("/pcm-worklet.js");
      const recorderNode = new AudioWorkletNode(audioContext, "pcm-processor", {
        processorOptions: {
          sampleRate: 16000,
          inputSampleRate: audioContext.sampleRate
        }
      });
      source.connect(recorderNode).connect(audioContext.destination);

      // WebSocket → STT + réponse vocale
      const ws = new WebSocket(`${WS_URL}/live_stream/user1?lang=fr&room_id=room1`);
      wsRef.current = ws;
      ws.binaryType = "arraybuffer";

      ws.onopen = () => {
        ws.send(JSON.stringify({ type: "start", sampleRate: 16000, format: "pcm16", channels: 1 }));
        setRecording(true);
        setIsProcessing(false);
      };

      ws.onmessage = (event) => {
        const msg = event.data;
        if (typeof msg === "string") {
          try {
            const data = JSON.parse(msg);
            if (data.type === "pong") {
              console.debug("Pong reçu du serveur");
            } else {
              setResponseText((prev) => prev + (data.message || msg) + " ");
            }
          } catch (e) {
            // Transcription utilisateur (non affichée, mais stockée pour debug si besoin)
            if (msg.startsWith("user1 (fr):")) {
              setTranscript((prev) => prev + msg.replace("user1 (fr):", "").trim() + " ");
            }
            // Réponse système
            else if (msg.startsWith("Système:")) {
              setResponseText((prev) => prev + msg.replace("Système:", "").trim() + " ");
            }
          }
        } else {
          // Réception audio de l’assistant
          const blob = new Blob([msg], { type: "audio/wav" });
          const url = URL.createObjectURL(blob);
          if (audioRef?.current) {
            audioRef.current.src = url;
            audioRef.current.play().catch((err) => console.error("Erreur lecture audio:", err));
          }
        }
      };

      ws.onerror = (err) => {
        console.error("Erreur WebSocket:", err);
        stopRecording();
      };

      ws.onclose = () => stopRecording();

      // Envoi des chunks PCM
      recorderNode.port.onmessage = (e) => {
        if (ws.readyState === WebSocket.OPEN && e.data?.buffer) {
          ws.send(e.data.buffer);
        }
      };

      // Keep-alive ping
      wsRef.current.pingInterval = setInterval(() => {
        if (ws.readyState === WebSocket.OPEN) {
          ws.send(JSON.stringify({ type: "ping" }));
        }
      }, 25000);

    } catch (err) {
      console.error("Erreur enregistrement:", err);
      stopRecording();
      alert("Microphone inaccessible: " + err.message);
    }
  };

  const stopRecording = () => {
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: "stop" }));
      clearInterval(wsRef.current.pingInterval);
      // On laisse le serveur fermer la connexion
    }
    mediaStreamRef.current?.getTracks().forEach(t => t.stop());
    mediaStreamRef.current = null;
    audioContextRef.current?.close();

    // Ajouter uniquement la réponse de l'assistant à l'historique
    if (responseText.trim()) {
      setMessages(prev => [
        ...prev,
        { sender: "assistant", text: responseText.trim(), timestamp: new Date() }
      ]);
    }

    // Réinitialiser les états
    setRecording(false);
    setIsProcessing(false);
    setTranscript("");
    setResponseText("");
  };

  // Formatage heure
  const formatTime = (date) => date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

  // ───────────── RENDU UI ─────────────
  return (
    <div className="flex flex-col h-full">
      {/* Zone messages */}
      <div className="flex-1 overflow-y-auto p-3 space-y-3 bg-gray-50/50 rounded-2xl shadow-inner">
        <AnimatePresence initial={false}>
          {messages.map((msg, idx) => (
            <motion.div
              key={idx}
              initial={{ opacity: 0, y: 10 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0 }}
              className={`flex flex-col ${msg.sender === "user" ? "items-end" : "items-start"}`}
            >
              <div className="flex items-center mb-1">
                <div className={`w-8 h-8 rounded-full flex items-center justify-center mr-2 ${msg.sender === "user" ? "bg-blue-100 text-blue-600" : "bg-indigo-100 text-indigo-600"}`}>
                  {msg.sender === "user" ? <FiUser size={16} /> : <div className="w-4 h-4 bg-indigo-600 rounded-full" />}
                </div>
                <span className="text-xs text-gray-500">
                  {msg.sender === "user" ? "Vous" : "Assistant"} • {formatTime(msg.timestamp)}
                </span>
              </div>
              <div className={`p-4 rounded-2xl max-w-[85%] shadow-md ${msg.sender === "user" ? "bg-blue-500 text-white" : "bg-white text-gray-800"}`}>
                {msg.text}
              </div>
            </motion.div>
          ))}
        </AnimatePresence>
        <div ref={messagesEndRef} />
      </div>

      {/* Input texte + micro */}
      <div className="flex items-center space-x-2 mt-3">
        <div className="flex-1 flex bg-white/80 backdrop-blur-sm rounded-xl border border-gray-200 overflow-hidden">
          <input
            type="text"
            className="flex-1 px-4 py-3 focus:outline-none bg-transparent"
            placeholder="Écrivez votre message..."
            value={inputText}
            onChange={e => setInputText(e.target.value)}
            onKeyDown={handleKeyDown}
            disabled={isLoading || recording}
          />
          <button
            className={`flex items-center justify-center w-14 transition-colors ${isLoading || !inputText.trim() ? "bg-gray-300 text-gray-500" : "bg-gradient-to-r from-blue-500 to-indigo-600 text-white hover:from-blue-600 hover:to-indigo-700"}`}
            onClick={sendMessage}
            disabled={isLoading || !inputText.trim() || recording}
          >
            {isLoading ? <div className="w-5 h-5 border-2 border-white border-t-transparent rounded-full animate-spin" /> : <FiSend size={20} />}
          </button>
        </div>

        {/* Bouton micro */}
        <button
          onClick={recording ? stopRecording : startRecording}
          disabled={isProcessing}
          className={`w-16 h-16 rounded-full shadow-xl transition transform hover:scale-105 ${recording ? "bg-gradient-to-r from-blue-500 to-indigo-600 text-white" : "bg-gradient-to-r from-red-500 to-red-600 text-white"}`}
        >
          {recording ? <FaStop size={24} /> : (isProcessing ? <div className="w-6 h-6 border-2 border-white border-t-transparent rounded-full animate-spin" /> : <FaMicrophone size={24} />)}
        </button>
      </div>
    </div>
  );
}