import React, { useState, useRef, useEffect } from "react";
import { FiSend, FiUser } from "react-icons/fi";
import { motion, AnimatePresence } from "framer-motion";
import axios from "axios";
import { API_LLM, API_TTS } from "../config/api";

export default function ChatBox({ onAudioGenerated }) {
  const [messages, setMessages] = useState([]);
  const [inputText, setInputText] = useState("");
  const [isLoading, setIsLoading] = useState(false);
  const messagesEndRef = useRef(null);

  const scrollToBottom = () => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  };

  useEffect(() => {
    scrollToBottom();
  }, [messages]);

  const sendMessage = async () => {
    const userMsg = inputText.trim();
    if (!userMsg || isLoading) return;

    setIsLoading(true);
    const newUserMsg = { sender: "user", text: userMsg, timestamp: new Date() };
    setMessages((prev) => [...prev, newUserMsg]);
    setInputText("");

    try {
      // 🔹 Requête LLM
      const llmResponse = await axios.post(API_LLM, { text: userMsg });
      const assistantText =
        llmResponse.data?.response || "Je n'ai pas compris votre demande.";
      const lang = llmResponse.data?.lang || "fr";

      const assistantMsg = {
        sender: "assistant",
        text: assistantText,
        timestamp: new Date(),
      };
      setMessages((prev) => [...prev, assistantMsg]);

      // 🔹 Requête TTS
      const ttsResponse = await axios.post(API_TTS, { text: assistantText, lang });
      const audioUrl = ttsResponse.data?.url; // ✅ directement l'URL envoyée par le backend
      if (audioUrl) {
        console.log("Génération TTS réussie, URL :", audioUrl);

        // Test lecture immédiate
        const audioTest = new Audio(audioUrl);
        audioTest.play().catch(err => console.error("Erreur test lecture audio :", err));

        if (onAudioGenerated) onAudioGenerated(audioUrl);
      } else {
        console.error("Aucune URL reçue de TTS");
      }
    } catch (err) {
      console.error("Erreur lors de la génération du message ou TTS :", err);
      setMessages((prev) => [
        ...prev,
        {
          sender: "assistant",
          text: "Erreur serveur, veuillez réessayer.",
          timestamp: new Date(),
        },
      ]);
    } finally {
      setIsLoading(false);
    }
  };

  const handleKeyDown = (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      sendMessage();
    }
  };

  const formatTime = (date) =>
    date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

  return (
    <div className="flex flex-col h-full">
      <div className="flex-1 overflow-y-auto p-3 space-y-3 bg-gray-50/50 rounded-2xl shadow-inner">
        <AnimatePresence initial={false}>
          {messages.map((msg, idx) => (
            <motion.div
              key={idx}
              initial={{ opacity: 0, y: 10 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0 }}
              className={`flex flex-col ${
                msg.sender === "user" ? "items-end" : "items-start"
              }`}
            >
              <div className="flex items-center mb-1">
                <div
                  className={`w-8 h-8 rounded-full flex items-center justify-center mr-2 ${
                    msg.sender === "user"
                      ? "bg-blue-100 text-blue-600"
                      : "bg-indigo-100 text-indigo-600"
                  }`}
                >
                  {msg.sender === "user" ? (
                    <FiUser size={16} />
                  ) : (
                    <div className="w-4 h-4 bg-indigo-600 rounded-full" />
                  )}
                </div>
                <span className="text-xs text-gray-500">
                  {msg.sender === "user" ? "Vous" : "Assistant"} •{" "}
                  {formatTime(msg.timestamp)}
                </span>
              </div>
              <div
                className={`p-4 rounded-2xl max-w-[85%] shadow-md ${
                  msg.sender === "user"
                    ? "bg-blue-500 text-white"
                    : "bg-white text-gray-800"
                }`}
              >
                {msg.text}
              </div>
            </motion.div>
          ))}
        </AnimatePresence>
        <div ref={messagesEndRef} />
      </div>

      <div className="flex items-center space-x-2 mt-3">
        <div className="flex-1 flex bg-white/80 backdrop-blur-sm rounded-xl border border-gray-200 overflow-hidden">
          <input
            type="text"
            className="flex-1 px-4 py-3 focus:outline-none bg-transparent"
            placeholder="Écrivez votre message..."
            value={inputText}
            onChange={(e) => setInputText(e.target.value)}
            onKeyDown={handleKeyDown}
            disabled={isLoading}
          />
          <button
            className={`flex items-center justify-center w-14 transition-colors ${
              isLoading || !inputText.trim()
                ? "bg-gray-300 text-gray-500"
                : "bg-gradient-to-r from-blue-500 to-indigo-600 text-white hover:from-blue-600 hover:to-indigo-700"
            }`}
            onClick={sendMessage}
            disabled={isLoading || !inputText.trim()}
          >
            {isLoading ? (
              <div className="w-5 h-5 border-2 border-white border-t-transparent rounded-full animate-spin" />
            ) : (
              <FiSend size={20} />
            )}
          </button>
        </div>
      </div>
    </div>
  );
}
