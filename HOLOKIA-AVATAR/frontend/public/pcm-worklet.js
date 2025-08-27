class PCMProcessor extends AudioWorkletProcessor {
  constructor(options) {
    super();
    const o = options?.processorOptions || {};
    this.targetSampleRate = o.sampleRate || 16000;
    this.inputSampleRate = o.inputSampleRate || sampleRate;
    this.chunkSize = o.chunkSize || 1024;
    this.silenceThreshold = o.silenceThreshold || 0.01;
    this.silenceWindow = o.silenceWindow || 3;
    this.buffer = [];
    this.silenceCount = 0;

    this.port.onmessage = (e) => {
      const data = e.data || {};
      if (data.type === "flush") {
        this._flush();
      } else if (data.type === "config") {
        if (typeof data.targetSampleRate === "number") this.targetSampleRate = data.targetSampleRate;
        if (typeof data.inputSampleRate === "number") this.inputSampleRate = data.inputSampleRate;
        if (typeof data.chunkSize === "number" && data.chunkSize > 0) this.chunkSize = data.chunkSize;
        if (typeof data.silenceThreshold === "number") this.silenceThreshold = data.silenceThreshold;
        if (typeof data.silenceWindow === "number") this.silenceWindow = data.silenceWindow;
      }
    };
  }

  _isSilence(chunk) {
    if (!chunk || chunk.length === 0) return true;
    let sum = 0;
    for (let i = 0; i < chunk.length; i++) {
      sum += chunk[i] * chunk[i];
    }
    const rms = Math.sqrt(sum / chunk.length);
    return rms < this.silenceThreshold;
  }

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
    if (this.buffer.length >= this.chunkSize) {
      const take = this.buffer.splice(0, this.chunkSize);
      if (take.length === 0) return;
      const f32 = new Float32Array(take);
      const pcm16 = this._floatTo16BitPCM(f32);
      this.port.postMessage({ buffer: pcm16.buffer }, [pcm16.buffer]);
    }
  }

  _flush() {
    if (this.buffer.length > 0) {
      const f32 = new Float32Array(this.buffer);
      this.buffer.length = 0;
      const pcm16 = this._floatTo16BitPCM(f32);
      this.port.postMessage({ buffer: pcm16.buffer }, [pcm16.buffer]);
    }
  }

  process(inputs) {
    const input = inputs[0];
    if (!input || input.length === 0) return true;

    const channel = input[0];
    if (!channel) return true;

    if (this._isSilence(channel)) {
      this.silenceCount++;
      if (this.silenceCount >= this.silenceWindow) {
        return true;
      }
    } else {
      this.silenceCount = 0;
    }

    const resampled = this._resampleFloat32(channel, this.inputSampleRate, this.targetSampleRate);

    for (let i = 0; i < resampled.length; i++) {
      this.buffer.push(resampled[i]);
      if (this.buffer.length >= this.chunkSize) {
        this._emitChunkIfReady();
      }
    }
    return true;
  }
}

registerProcessor("pcm-processor", PCMProcessor);