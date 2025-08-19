import React, { useState, useRef, useEffect } from "react";
import { FaMicrophone, FaStop } from "react-icons/fa";
import { motion } from "framer-motion";
import { WS_URL } from "../config/api";

export default function VoiceChat() {
  const [recording, setRecording] = useState(false);
  const [transcript, setTranscript] = useState("");
  const [responseText, setResponseText] = useState("");
  const [isProcessing, setIsProcessing] = useState(false);

  const audioRef = useRef(null);
  const audioContextRef = useRef(null);
  const mediaStreamRef = useRef(null);
  const wsRef = useRef(null);
  const sampleRateRef = useRef(16000);

  useEffect(() => {
    return () => stopRecording(); // cleanup à la fermeture du composant
  }, []);

  const startRecording = async () => {
    try {
      setTranscript("");
      setResponseText("");
      setIsProcessing(true);

      // Création de l'AudioContext
      const audioContext = new (window.AudioContext || window.webkitAudioContext)();
      audioContextRef.current = audioContext;
      sampleRateRef.current = audioContext.sampleRate;

      // Accès au micro
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          sampleRate: sampleRateRef.current,
          channelCount: 1,
          noiseSuppression: true,
          echoCancellation: true
        }
      });
      mediaStreamRef.current = stream;

      const source = audioContext.createMediaStreamSource(stream);

      // Charger le PCMProcessor
      await audioContext.audioWorklet.addModule("/pcm-worklet.js");
      const recorderNode = new AudioWorkletNode(audioContext, "pcm-processor", {
        processorOptions: { sampleRate: 16000 }
      });
      source.connect(recorderNode).connect(audioContext.destination);

      // Connexion WebSocket
      const ws = new WebSocket(`${WS_URL}/live_stream/user1?lang=fr&room_id=room1`);
      wsRef.current = ws;
      ws.binaryType = "arraybuffer";

      ws.onopen = () => {
        ws.send(JSON.stringify({
          type: "start",
          sampleRate: 16000,
          format: "pcm16",
          channels: 1
        }));
        setRecording(true);
        setIsProcessing(false);
      };

      ws.onmessage = async (event) => {
        const msg = event.data;
        if (typeof msg === "string") {
          if (msg.startsWith("🔄")) {
            setTranscript(prev => prev + msg.replace("🔄", "") + " ");
          } else {
            setResponseText(prev => prev + msg + " ");
          }
        } else {
          // Réception audio
          const blob = new Blob([msg], { type: "audio/wav" });
          const url = URL.createObjectURL(blob);
          if (audioRef.current) {
            audioRef.current.src = url;
            try { await audioRef.current.play(); } 
            catch (err) { console.error("Erreur lecture audio:", err); }
          }
        }
      };

      ws.onerror = (err) => {
        console.error("WebSocket error:", err);
        stopRecording();
      };

      ws.onclose = () => stopRecording();

      // Envoi PCM via AudioWorklet
      recorderNode.port.onmessage = (e) => {
        if (ws.readyState === WebSocket.OPEN && e.data?.buffer) {
          ws.send(e.data.buffer);
        }
      };

      // Ping régulier pour maintenir la connexion
      wsRef.current.pingInterval = setInterval(() => {
        if (ws.readyState === WebSocket.OPEN) {
          ws.send(JSON.stringify({ type: "ping" }));
        }
      }, 25000);

    } catch (err) {
      console.error("Erreur démarrage enregistrement:", err);
      stopRecording();
      alert("Erreur microphone: " + (err.message || "Accès refusé"));
    }
  };

  const stopRecording = () => {
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: "stop" }));
      if (wsRef.current.pingInterval) clearInterval(wsRef.current.pingInterval);
      wsRef.current.close();
    }
    if (mediaStreamRef.current) {
      mediaStreamRef.current.getTracks().forEach(t => t.stop());
      mediaStreamRef.current = null;
    }
    if (audioContextRef.current?.state !== "closed") {
      audioContextRef.current.close();
    }
    setRecording(false);
    setIsProcessing(false);
  };

  return (
    <div className="flex flex-col h-full space-y-3">
      <audio ref={audioRef} style={{ display: "none" }} />
      <motion.div className="flex-1 overflow-y-auto p-3 bg-gray-50/50 rounded-2xl shadow-inner">
        <div className="mb-4">
          <h2 className="text-xl font-semibold text-gray-800">Assistant Vocal</h2>
          <p className="text-gray-500 text-sm">Parlez pour interagir avec votre assistant</p>
        </div>

        <div className="mb-4">
          <motion.div className="bg-white p-4 rounded-2xl shadow-sm min-h-[80px]">
            {transcript || <span className="text-gray-400 italic">Votre voix apparaîtra ici...</span>}
          </motion.div>
        </div>

        <div>
          <motion.div className="bg-white p-4 rounded-2xl shadow-sm min-h-[80px]">
            {isProcessing ? (
              <div className="flex items-center space-x-1">
                <div className="w-3 h-3 bg-indigo-500 rounded-full animate-pulse"></div>
                <div className="w-3 h-3 bg-indigo-500 rounded-full animate-pulse delay-100"></div>
                <div className="w-3 h-3 bg-indigo-500 rounded-full animate-pulse delay-200"></div>
              </div>
            ) : responseText || "La réponse de l'assistant apparaîtra ici..."}
          </motion.div>
        </div>
      </motion.div>

      <div className="flex justify-center mt-3">
        {!recording ? (
          <button
            onClick={startRecording}
            disabled={isProcessing}
            className={`w-16 h-16 rounded-full shadow-xl transition transform hover:scale-105 ${
              isProcessing ? "bg-gray-400" : "bg-gradient-to-r from-red-500 to-red-600 text-white"
            }`}
          >
            {isProcessing ? <div className="w-6 h-6 border-2 border-white border-t-transparent rounded-full animate-spin" /> : <FaMicrophone size={24} />}
          </button>
        ) : (
          <button
            onClick={stopRecording}
            className="w-16 h-16 rounded-full shadow-xl bg-gradient-to-r from-blue-500 to-indigo-600 text-white transition transform hover:scale-105"
          >
            <FaStop size={24} />
          </button>
        )}
      </div>
    </div>
  );
}
