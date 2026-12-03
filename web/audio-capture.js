class PCM16CaptureProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.frameSamples = 320;
    this.pending = new Int16Array(this.frameSamples);
    this.offset = 0;
    this.inputSamples = 0;
    this.nextOutputPosition = 0;
    this.previousSample = 0;
    this.hasPreviousSample = false;
    this.sampleStep = sampleRate / 16000;
    this.squareSum = 0;
    this.port.onmessage = (event) => {
      if (event.data && event.data.type === "flush") {
        this.flush();
        this.port.postMessage({ type: "flushed" });
      }
    };
  }

  flush() {
    if (this.offset === 0) {
      return;
    }
    const pcm = this.pending.slice(0, this.offset);
    const rms = Math.sqrt(this.squareSum / this.offset) / 32768;
    this.port.postMessage({ type: "frame", pcm, rms }, [pcm.buffer]);
    this.pending = new Int16Array(this.frameSamples);
    this.offset = 0;
    this.squareSum = 0;
  }

  process(inputs) {
    const input = inputs[0] && inputs[0][0];
    if (!input) {
      return true;
    }

    for (const currentSample of input) {
      const currentPosition = this.inputSamples;
      if (!this.hasPreviousSample) {
        this.previousSample = currentSample;
        this.hasPreviousSample = true;
        this._pushSample(currentSample);
        this.nextOutputPosition += this.sampleStep;
      } else {
        while (this.nextOutputPosition <= currentPosition) {
          const fraction = this.nextOutputPosition - (currentPosition - 1);
          const outputSample =
            this.previousSample * (1 - fraction) + currentSample * fraction;
          this._pushSample(outputSample);
          this.nextOutputPosition += this.sampleStep;
        }
        this.previousSample = currentSample;
      }
      this.inputSamples += 1;
    }
    return true;
  }

  _pushSample(sample) {
    const bounded = Math.max(-1, Math.min(1, sample));
    const pcm = bounded < 0 ? bounded * 32768 : bounded * 32767;
    this.pending[this.offset] = pcm;
    this.squareSum += pcm * pcm;
    this.offset += 1;
    if (this.offset === this.frameSamples) {
      this.flush();
    }
  }
}

registerProcessor("pcm16-capture", PCM16CaptureProcessor);
