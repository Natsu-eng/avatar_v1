class PCMProcessor extends AudioWorkletProcessor {
  constructor(options) {
    super();

    // Options
    const o = options?.processorOptions || {};
    this.targetSampleRate = o.sampleRate || 16000;
    this.inputSampleRate = o.inputSampleRate || sampleRate; // sampleRate global du worklet (AudioContext)
    this.chunkSize = o.chunkSize || 1024;

    // Buffer dynamique (évite la perte d'échantillons entre tours)
    this.buffer = [];

    // Listen messages from main thread (flush, reconfig, etc.)
    this.port.onmessage = (e) => {
      const data = e.data || {};
      if (data.type === "flush") {
        this._flush();
      } else if (data.type === "config") {
        if (typeof data.targetSampleRate === "number") this.targetSampleRate = data.targetSampleRate;
        if (typeof data.inputSampleRate === "number") this.inputSampleRate = data.inputSampleRate;
        if (typeof data.chunkSize === "number") this.chunkSize = data.chunkSize;
      }
    };
  }

  // Lin. resampling mono
  _resampleFloat32(buffer, inSR, outSR) {
    if (inSR === outSR) return buffer;
    const ratio = inSR / outSR;
    const newLength = Math.max(1, Math.round(buffer.length / ratio));
    const out = new Float32Array(newLength);
    for (let i = 0; i < newLength; i++) {
      const idx = i * ratio;
      const idxFloor = Math.floor(idx);
      const idxCeil = Math.min(buffer.length - 1, idxFloor + 1);
      const t = idx - idxFloor;
      out[i] = (1 - t) * buffer[idxFloor] + t * buffer[idxCeil];
    }
    return out;
  }

  _floatTo16BitPCM(float32Array) {
    const out = new Int16Array(float32Array.length);
    for (let i = 0; i < float32Array.length; i++) {
      const s = Math.max(-1, Math.min(1, float32Array[i]));
      out[i] = s < 0 ? s * 0x8000 : s * 0x7FFF;
    }
    return out;
  }

  _emitChunkIfReady() {
    // concatène le buffer JS en Float32Array sans copie inutile
    if (this.buffer.length >= this.chunkSize) {
      const take = this.buffer.splice(0, this.chunkSize);
      const f32 = new Float32Array(take.length);
      for (let i = 0; i < take.length; i++) f32[i] = take[i];
      const pcm16 = this._floatTo16BitPCM(f32);
      this.port.postMessage({ buffer: pcm16.buffer }, [pcm16.buffer]);
    }
  }

  _flush() {
    if (this.buffer.length > 0) {
      const f32 = new Float32Array(this.buffer.length);
      for (let i = 0; i < this.buffer.length; i++) f32[i] = this.buffer[i];
      this.buffer.length = 0;
      const pcm16 = this._floatTo16BitPCM(f32);
      this.port.postMessage({ buffer: pcm16.buffer }, [pcm16.buffer]);
    }
  }

  process(inputs /*, outputs, parameters */) {
    const input = inputs[0];
    if (!input || input.length === 0) return true;

    const channel = input[0]; // mono
    if (!channel) return true;

    // Resample vers targetSampleRate si nécessaire
    const resampled = this._resampleFloat32(channel, this.inputSampleRate, this.targetSampleRate);

    // Push dans le buffer dynamique
    for (let i = 0; i < resampled.length; i++) {
      this.buffer.push(resampled[i]);
      // Émettre par paquets chunkSize
      if (this.buffer.length >= this.chunkSize) {
        this._emitChunkIfReady();
      }
    }

    return true;
  }
}

registerProcessor("pcm-processor", PCMProcessor);
