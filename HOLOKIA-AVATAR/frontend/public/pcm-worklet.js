class PCMProcessor extends AudioWorkletProcessor {
  constructor(options) {
    super();
    this.targetSampleRate = options.processorOptions?.sampleRate || 16000;
    this.inputSampleRate = options.processorOptions?.inputSampleRate || this.targetSampleRate;
    this.chunkSize = 1024; // Accumuler 1024 échantillons avant envoi
    this.accumulatedSamples = new Float32Array(this.chunkSize);
    this.sampleCount = 0;
  }

  floatTo16BitPCM(float32Array) {
    const pcm16 = new Int16Array(float32Array.length);
    for (let i = 0; i < float32Array.length; i++) {
      const s = Math.max(-1, Math.min(1, float32Array[i]));
      pcm16[i] = s < 0 ? s * 32768 : s * 32767;
    }
    return pcm16;
  }

  resample(buffer, inputSampleRate, outputSampleRate) {
    if (inputSampleRate === outputSampleRate) return buffer;
    const ratio = inputSampleRate / outputSampleRate;
    const newLength = Math.round(buffer.length / ratio);
    const resampled = new Float32Array(newLength);
    for (let i = 0; i < newLength; i++) {
      const idx = i * ratio;
      const idxFloor = Math.floor(idx);
      const idxCeil = Math.min(buffer.length - 1, Math.ceil(idx));
      const weight = idx - idxFloor;
      resampled[i] = buffer[idxFloor] * (1 - weight) + buffer[idxCeil] * weight;
    }
    return resampled;
  }

  process(inputs, outputs, parameters) {
    const input = inputs[0];
    if (!input || input.length === 0) return true;

    const channelData = input[0];
    if (!channelData) return true;

    const resampledData = this.resample(channelData, this.inputSampleRate, this.targetSampleRate);

    // Accumuler les échantillons
    for (let i = 0; i < resampledData.length; i++) {
      if (this.sampleCount < this.chunkSize) {
        this.accumulatedSamples[this.sampleCount++] = resampledData[i];
      }
      if (this.sampleCount >= this.chunkSize) {
        const pcmChunk = this.floatTo16BitPCM(this.accumulatedSamples);
        this.port.postMessage({ buffer: pcmChunk.buffer }, [pcmChunk.buffer]);
        this.accumulatedSamples = new Float32Array(this.chunkSize);
        this.sampleCount = 0;
      }
    }

    return true;
  }
}

registerProcessor("pcm-processor", PCMProcessor);