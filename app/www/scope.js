// Keep native playback connected until the browser allows Web Audio.
export function scope(media, canvas, label) {
  const ctx = canvas.getContext("2d");
  const peakValue = document.createElement("span");
  let audio,
    analyser,
    samples,
    spectrum = true,
    frame;
  const dbMin = -96;
  const waveformSize = 2048;
  function draw() {
    cancelAnimationFrame(frame);
    const w = canvas.width,
      h = canvas.height;
    if (!w || !h) return;
    ctx.clearRect(0, 0, w, h);
    const gradient = ctx.createLinearGradient(0, 0, w, 0);
    gradient.addColorStop(0, "#76ebd2");
    gradient.addColorStop(0.55, "#76bcff");
    gradient.addColorStop(1, "#bf9cff");
    ctx.fillStyle = "#ffffff10";
    for (let i = 1; i < 4; i++) ctx.fillRect(0, (h * i) / 4, w, 1);
    ctx.fillStyle = ctx.strokeStyle = gradient;
    if (spectrum) {
      analyser?.getFloatFrequencyData(samples);
      const hz = audio?.sampleRate / analyser?.fftSize;
      const count = Math.min(160, Math.floor(canvas.clientWidth / 5));
      const bin = (i) => Math.round((20 * 1000 ** (i / count)) / hz);
      let strongest = dbMin,
        frequency;
      for (let i = 0; i < count; i++) {
        let peak = dbMin;
        if (analyser)
          for (
            let j = bin(i);
            j < Math.max(bin(i) + 1, bin(i + 1)) &&
            j < analyser.frequencyBinCount;
            j++
          ) {
            peak = Math.max(peak, samples[j]);
            if (samples[j] > strongest) {
              strongest = samples[j];
              frequency = Math.round(j * hz);
            }
          }
        const height = Math.max(1, (h * (peak - dbMin)) / -dbMin);
        ctx.fillRect((i * w) / count, h - height, (w / count) * 0.72, height);
      }
      label.textContent = frequency
        ? frequency + " Hz · " + strongest.toFixed(1) + " dB"
        : "20 Hz – 20 kHz · −96…0 dB";
    } else {
      analyser?.getFloatTimeDomainData(samples);
      let peak = 0;
      const waveform = samples?.subarray(-waveformSize);
      if (waveform) {
        for (const sample of waveform) peak = Math.max(peak, Math.abs(sample));
      }
      const db = peak ? (20 * Math.log10(peak)).toFixed(1).replace("-", "−") : "−∞";
      peakValue.textContent = db;
      ctx.lineWidth = 1.5 * devicePixelRatio;
      ctx.beginPath();
      for (let i = 0; i <= w; i++) {
        const sample = waveform?.[Math.floor((i * (waveformSize - 1)) / w)] || 0;
        ctx.lineTo(i, h * (0.5 - 0.48 * sample));
      }
      ctx.stroke();
    }
    if (analyser && !media.paused) frame = requestAnimationFrame(draw);
  }
  new ResizeObserver(() => {
    canvas.width = Math.round(canvas.clientWidth * devicePixelRatio);
    canvas.height = Math.round(canvas.clientHeight * devicePixelRatio);
    draw();
  }).observe(canvas);
  media.addEventListener("playing", draw);
  function connect() {
    if (analyser || audio.state !== "running") return;
    analyser = audio.createAnalyser();
    analyser.fftSize = 8192;
    analyser.minDecibels = dbMin;
    analyser.maxDecibels = 0;
    analyser.smoothingTimeConstant = 0.72;
    samples = new Float32Array(analyser.fftSize);
    audio
      .createMediaElementSource(media)
      .connect(analyser)
      .connect(audio.destination);
    draw();
  }
  function activate() {
    if (!audio && window.AudioContext) {
      audio = new AudioContext();
      audio.onstatechange = connect;
      connect();
    }
  }
  return {
    activate,
    resume() {
      activate();
      audio?.resume();
    },
    mode(value) {
      spectrum = value;
      if (!spectrum) label.replaceChildren("峰值 · ", peakValue, " dBFS");
      draw();
    },
  };
}
