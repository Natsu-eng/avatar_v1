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
  const isStoppingRef = useRef(false); // Indique qu’on est en train d’arrêter
  const workletNodeRef = useRef(null);    // Conserve AudioWorkletNode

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
    if (recording || isProcessing) return;
    isStoppingRef.current = false;

    try {
      setTranscript("");
      setResponseText("");
      setIsProcessing(true);

      // 1) AudioContext (16k si dispo, sinon resample côté worklet)
      const audioContext = new (window.AudioContext || window.webkitAudioContext)({
        sampleRate: 16000,
      });
      audioContextRef.current = audioContext;

      // 2) getUserMedia (mono)
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });
      mediaStreamRef.current = stream;

      // 3) Source + Worklet (servi depuis /public → /pcm-worklet.js)
      const source = audioContext.createMediaStreamSource(stream);
      await audioContext.audioWorklet.addModule("/pcm-worklet.js");

      const inputSR = audioContext.sampleRate || 48000;
      sampleRateRef.current = 16000;

      const recorderNode = new AudioWorkletNode(audioContext, "pcm-processor", {
        processorOptions: {
          sampleRate: 16000,
          inputSampleRate: inputSR,
          chunkSize: 1024, // ~64ms @16k
        },
      });
      workletNodeRef.current = recorderNode;

      // IMPORTANT : pas de connexion au destination → pas d'écho
      source.connect(recorderNode);

      // 4) WebSocket
      const ws = new WebSocket(`${WS_URL}/live_stream/user1?lang=fr&room_id=room1`);
      ws.binaryType = "arraybuffer";
      wsRef.current = ws;

      ws.onopen = () => {
        // annonce du format au backend
        ws.send(JSON.stringify({ type: "start", sampleRate: 16000, format: "pcm16", channels: 1 }));
        setRecording(true);
        setIsProcessing(false);
      };

      // Réception des messages du backend (texte + wav bytes)
      ws.onmessage = async (event) => {
        const msg = event.data;
        if (typeof msg === "string") {
          try {
            const data = JSON.parse(msg);
            if (data.type === "pong") return;
            // Réponse textuelle progressive (si utile)
            if (typeof data.message === "string") {
              setResponseText((prev) => prev + data.message + " ");
            }
          } catch {
            if (msg.startsWith("user1 (fr):")) {
              setTranscript((prev) => prev + msg.replace("user1 (fr):", "").trim() + " ");
            } else if (msg.startsWith("Système:")) {
              setResponseText((prev) => prev + msg.replace("Système:", "").trim() + " ");
            }
          }
        } else {
          // Blob WAV renvoyé
          const blob = new Blob([msg], { type: "audio/wav" });
          const url = URL.createObjectURL(blob);
          if (audioRef?.current) {
            audioRef.current.src = url;
            try { await audioRef.current.play(); } catch (err) { console.error("Lecture audio:", err); }
          }
        }
      };

      ws.onerror = (err) => {
        console.error("Erreur WebSocket:", err);
        safeStopRecording();
      };

      ws.onclose = () => {
        // Évite l’appel récursif si nous fermons nous-mêmes
        if (!isStoppingRef.current) {
          safeStopRecording();
        }
      };

      // 5) Émission des chunks PCM16 depuis le Worklet
      recorderNode.port.onmessage = (e) => {
        const { buffer } = e.data || {};
        if (!buffer) return;
        if (ws.readyState === WebSocket.OPEN) {
          try {
            ws.send(buffer);
          } catch {}
        }
      };

      // 6) Ping keep-alive
      wsRef.current.pingInterval = setInterval(() => {
        if (ws.readyState === WebSocket.OPEN) {
          ws.send(JSON.stringify({ type: "ping" }));
        }
      }, 25000);

    } catch (err) {
      console.error("Erreur enregistrement:", err);
      alert("Microphone inaccessible: " + (err?.message || err));
      safeStopRecording();
    }
  };

  // Flush Worklet + fermeture ordonnée
  const safeStopRecording = () => {
    if (isStoppingRef.current) return;
    isStoppingRef.current = true;

    // 1) Flush du worklet (envoie les derniers < chunk)
    try {
      workletNodeRef.current?.port?.postMessage({ type: "flush" });
    } catch {}

    // 2) Stop WS (si ouvert)
    try {
      if (wsRef.current?.readyState === WebSocket.OPEN) {
        wsRef.current.send(JSON.stringify({ type: "stop" }));
      }
    } catch {}

    try {
      if (wsRef.current?.pingInterval) {
        clearInterval(wsRef.current.pingInterval);
      }
    } catch {}

    try {
      if (wsRef.current && wsRef.current.readyState <= 1) {
        // CONNECTING(0) / OPEN(1)
        wsRef.current.close();
      }
    } catch {}

    // 3) Stop tracks + close audioContext
    try {
      mediaStreamRef.current?.getTracks()?.forEach(t => t.stop());
    } catch {}
    mediaStreamRef.current = null;

    try {
      audioContextRef.current?.close();
    } catch {}
    audioContextRef.current = null;

    // 4) Historiser la dernière réponse textuelle éventuelle
    if (responseText.trim()) {
      setMessages(prev => [
        ...prev,
        { sender: "assistant", text: responseText.trim(), timestamp: new Date() },
      ]);
    }

    // 5) Reset états
    setRecording(false);
    setIsProcessing(false);
    setTranscript("");
    setResponseText("");

    // refs
    workletNodeRef.current = null;
    wsRef.current = null;
  };

  const stopRecording = () => {
    safeStopRecording();
  };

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
    className={`w-16 h-16 rounded-full shadow-xl transition transform hover:scale-105 
      ${recording ? "bg-gradient-to-r from-blue-500 to-indigo-600 text-white" : "bg-gradient-to-r from-red-500 to-red-600 text-white"}
      flex items-center justify-center`}
  >
    {recording ? (
      <FaStop size={24} />
    ) : (
      isProcessing ? (
        <div className="w-6 h-6 border-2 border-white border-t-transparent rounded-full animate-spin" />
      ) : (
        <FaMicrophone size={24} />
      )
    )}
</button>

      </div>
    </div>
  );
}