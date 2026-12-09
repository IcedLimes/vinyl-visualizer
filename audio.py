"""Audio side: records what the music app plays from PipeWire (through parec)
and turns it into the spectrum ring's levels and the record's beat pulse."""

import collections
import json
import math
import os
import select
import subprocess
import threading
import time

import numpy as np

import sources

RATE = 48000
FFT_SIZE = 2048
HOP = 512               # analysis step: 10.7 ms, two per 1024-sample PipeWire block
HOP_TIME = HOP / RATE
QUANTUM = 1024 / 48000  # PipeWire's default processing block, for latencies given in blocks

# Delays around the analysis, for lining the pulse up with what you hear.
CAPTURE_LATENCY = 0.030  # graph block, capture buffer and analysis window, before a hit is seen
RENDER_LATENCY = 0.033   # waiting for the next frame, the compositor and the display
LEAD = 0.030             # land a touch before the sound: that's where sync feels exact


class Capture:
    """Keeps the newest samples of the music app's own output stream, so system
    sounds don't move the record. While it has no stream open (Spotify closes
    it after a while paused) it listens to the default speakers and switches
    back as soon as the stream reappears. source="system" always uses the
    speakers. listen_to() moves it to another app's stream."""

    def __init__(self, source="player", app=sources.SPOTIFY):
        self.source = "system" if source == "system" else "player"
        self.app = app             # whose stream to hear (a sources.Source)
        self._ring = np.zeros((RATE, 2), dtype=np.float32)  # stereo: vocals sit in the centre
        self._written = 0          # samples captured so far
        self._last_write = 0.0     # when the newest of them arrived
        self._lock = threading.Lock()
        self._proc = None
        self._stopped = False
        self.output_latency = 0.0  # seconds before what we capture reaches the listener

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()
        threading.Thread(target=self._watch_latency, daemon=True).start()

    def stop(self):
        self._stopped = True
        if self._proc:
            self._proc.kill()

    def listen_to(self, app):
        """Hear another app's stream from now on (the player followed changed)."""
        if app is not None and app != self.app:
            self.app = app
            if self.source == "player" and self._proc:
                self._proc.kill()  # _run starts over on the new app's stream

    def position(self):
        """(samples captured so far, monotonic time the newest one arrived)."""
        with self._lock:
            return self._written, self._last_write

    def read(self, end, n=FFT_SIZE):
        """The n stereo frames ending at frame number `end`, shape (n, 2)."""
        with self._lock:
            return self._ring.take(np.arange(end - n, end), axis=0, mode="wrap")

    def _push(self, samples):
        samples = samples.reshape(-1, 2)[-len(self._ring):]
        with self._lock:
            idx = np.arange(self._written, self._written + len(samples)) % len(self._ring)
            self._ring[idx] = samples
            self._written += len(samples)
            self._last_write = time.monotonic()

    def _run(self):
        while not self._stopped:
            stream = find_stream(self.app) if self.source == "player" else None
            cmd = ["parec", "--raw", "--format=float32le", f"--rate={RATE}", "--channels=2",
                   "--latency-msec=15", "--client-name=vinyl-visualizer"]
            if stream is not None:
                # When the stream ends, PipeWire would otherwise link the
                # capture to the default source instead: the microphone.
                cmd += [f"--monitor-stream={stream}", "--property=node.dont-reconnect=true"]
            else:
                cmd.append("--device=@DEFAULT_MONITOR@")
            try:
                self._proc = proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                                     stderr=subprocess.DEVNULL)
            except FileNotFoundError:
                print("vinyl: parec is not installed, so the record won't react to music")
                return
            self._read(proc, stream)
            proc.kill()
            proc.wait()
            time.sleep(0.5)

    def _read(self, proc, stream):
        """Reads parec until it ends, or until the app's stream changes: it
        ended (the app closed it or restarted), a newer one is playing, or
        it reappeared while this listens to the speakers."""
        fd = proc.stdout.fileno()
        leftover = b""
        next_look = time.monotonic() + 2
        while True:
            if self.source == "player" and time.monotonic() > next_look:
                if find_stream(self.app) != stream:
                    return
                next_look = time.monotonic() + 2
            if not select.select([fd], [], [], 0.5)[0]:
                if proc.poll() is not None:
                    return
                continue
            data = os.read(fd, 16384)
            if not data:
                return
            data = leftover + data
            cut = len(data) - len(data) % 8  # whole stereo frames
            leftover = data[cut:]
            self._push(np.frombuffer(data[:cut], dtype=np.float32))

    def _watch_latency(self):
        while not self._stopped:
            self.output_latency = output_latency(self.app)
            time.sleep(3)  # picks up a switch between speakers and headphones


def _json(*cmd):
    try:
        return json.loads(subprocess.run(cmd, capture_output=True, text=True, timeout=2).stdout
                          or "null")
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def app_streams(app):
    """An app's playback streams (PulseAudio sink inputs), active ones first."""
    found = [s for s in _json("pactl", "-f", "json", "list", "sink-inputs") or []
             if sources.plays(app, s)]
    return sorted(found, key=lambda s: s.get("corked", False))


def find_stream(app):
    """Index of an app's playback stream, or None."""
    streams = app_streams(app)
    return streams[0]["index"] if streams else None


def output_latency(app):
    """How long the output the app plays on takes to sound what we capture from
    it: Bluetooth adds roughly 100-300 ms, wired outputs a few ms. PipeWire
    knows (pw-dump); pactl reports 0 for Bluetooth there, so it's the fallback."""
    streams = app_streams(app)
    sinks = _json("pactl", "-f", "json", "list", "sinks") or []
    sink = next((s for s in sinks if streams and s.get("index") == streams[0].get("sink")), None)
    if sink is None:
        default = subprocess.run(["pactl", "get-default-sink"], capture_output=True,
                                 text=True).stdout.strip() if sinks else ""
        sink = next((s for s in sinks if s.get("name") == default), None)
    if sink is None:
        return 0.0
    for node in _json("pw-dump", sink["name"]) or []:
        params = (node.get("info") or {}).get("params") or {}
        latencies = [p.get("minNs", 0) / 1e9 + p.get("minQuantum", 0) * QUANTUM
                     for p in params.get("Latency", []) if p.get("direction") == "Input"]
        if latencies:
            return max(latencies)
    return sink.get("latency", {}).get("actual", 0) / 1e6


def display_delay(output_latency, adjust=0.0):
    """How long to hold the visuals back so a hit shows just as it's heard.
    Over Bluetooth (~100-300 ms) that's most of the output latency; on wired
    output the sound is already quicker than the analysis, so it's 0."""
    return max(0.0, output_latency - CAPTURE_LATENCY - RENDER_LATENCY - LEAD + adjust)


class Tempo:
    """The song's tempo, and a grid of beats kept in step with it, from the
    onset strength: how much new sound each hop brings. Every half second it
    looks for the spacing at which the last 8 s of onsets repeat best (their
    autocorrelation), favouring tempos most songs have (Ellis 2007) and the
    one it already has, then lines the grid up with the hits. The record can
    then bounce on every beat, on time rather than after it's heard, while
    the tempo is clear; it fades out when it isn't (no steady beat)."""

    WINDOW = 8.0             # s of onsets the tempo is judged on
    EVERY = 0.5              # s between judgements
    BPM_RANGE = (60, 190)
    PRIOR_BPM, PRIOR_OCTAVES = 110.0, 0.9  # most songs sit near here
    DOUBLE = 0.25            # how much a tempo's fit at twice its spacing counts
    FLOOR = 1.0              # onset strengths (z-scores) below this aren't hits
    PHASE_WINDOW = 4.0       # s of onsets the beats are lined up with
    CLEAR = (0.08, 0.30)     # autocorrelation peak: no tempo below, a clear one above
    FADE = 1.0               # s: the bounce fades in and out this slowly

    def __init__(self):
        size = int(self.WINDOW / HOP_TIME)
        self._onsets = collections.deque(maxlen=size)
        self._times = collections.deque(maxlen=size)
        self._since = 0.0          # s since the last judgement
        self._quiet = 0.0          # s of silence in a row
        self.period = None         # s between beats
        self.origin = None         # the time of one beat: the rest are whole periods away
        self.clarity = 0.0         # how clear the tempo is, 0..1
        self.level = 0.0           # how much the beat shows: clarity, eased

    @property
    def bpm(self):
        return 60 / self.period if self.period else None

    def reset(self):
        """Another song: its tempo is found afresh (the bounce fades out meanwhile)."""
        self._onsets.clear()
        self._times.clear()
        self.period = self.origin = None
        self.clarity = 0.0

    def add(self, t, strength):
        """One hop's onset strength (None in silence)."""
        if strength is None:
            self._quiet += HOP_TIME
            if self._quiet > 1.0:  # stopped: the next song starts from scratch
                self.reset()
        else:
            self._quiet = 0.0
            # only clear onsets: the small ripple of a steady sound, scaled up
            # with the rest, can repeat as regularly as a beat
            self._onsets.append(min(max(strength - self.FLOOR, 0.0), 5.0))
            self._times.append(t)
        self._since += HOP_TIME
        if self._since >= self.EVERY:
            self._since = 0.0
            self._judge()
        self.level += (self.clarity - self.level) * (1 - math.exp(-HOP_TIME / self.FADE))

    def bounce(self, t):
        """The beat's bounce at time t, 0..1: full on a beat, fading by the next."""
        if self.period is None or self.level < 0.01:
            return 0.0
        since = (t - self.origin) % self.period
        return self.level * math.exp(-since / min(0.16, 0.3 * self.period))

    def _judge(self):
        x = np.array(self._onsets)
        if len(x) < 4.0 / HOP_TIME or x.std() < 1e-3:
            self.clarity = 0.0
            return
        # Only what changes from hop to hop counts: a song's slow swells
        # (a crescendo, a pad fading in and out) would read as a tempo.
        smooth = int(0.4 / HOP_TIME)
        centred = x - np.convolve(x, np.ones(smooth) / smooth, mode="same")
        n = len(centred)
        spectrum = np.fft.rfft(centred, 2 * n)
        acf = np.fft.irfft(spectrum * np.conj(spectrum))[:n]
        acf /= acf[0]
        lo = int(60 / self.BPM_RANGE[1] / HOP_TIME)
        hi = min(int(60 / self.BPM_RANGE[0] / HOP_TIME) + 1, n // 2 - 1)
        lags = np.arange(lo, hi + 1)
        bpm = 60 / (lags * HOP_TIME)
        # A beat repeats at twice its spacing too: count that in, so a tempo
        # whose double also fits beats one that only happens to fit once.
        score = acf[lags] + self.DOUBLE * acf[np.minimum(2 * lags, n - 1)]
        score = score * np.exp(-0.5 * (np.log2(bpm / self.PRIOR_BPM) / self.PRIOR_OCTAVES) ** 2)
        if self.period:  # keep to the tempo it has, rather than flip to a near one
            near = np.exp(-0.5 * (np.log2(bpm * self.period / 60) / 0.03) ** 2)
            score = score * (1 + 0.3 * near)
        i = int(np.argmax(score))
        lag = float(lags[i])
        if 0 < i < len(lags) - 1:  # between two lags: where the peak really is
            a, b, c = acf[lags[i] - 1], acf[lags[i]], acf[lags[i] + 1]
            if a - 2 * b + c < 0:
                lag += min(0.5, max(-0.5, 0.5 * (a - c) / (a - 2 * b + c)))
        period = lag * HOP_TIME
        clear = (acf[lags[i]] - self.CLEAR[0]) / (self.CLEAR[1] - self.CLEAR[0])
        steady = self.period is not None and abs(period / self.period - 1) < 0.04
        self.clarity = min(1.0, max(0.0, clear)) * (1.0 if steady else 0.4)
        self._line_up(x, period, steady)

    def _line_up(self, x, period, steady):
        """Sets the beats where the hits of the last few seconds fall best."""
        times = self._times
        steps = period / HOP_TIME
        count = max(2, int(self.PHASE_WINDOW / period))
        offsets = np.arange(int(round(steps)))
        back = np.round(np.arange(count)[:, None] * steps + offsets[None, :]).astype(int)
        back = np.minimum(back, len(x) - 1)
        fit = x[len(x) - 1 - back].sum(axis=0)    # each offset: the onsets on its beats
        beat = times[len(x) - 1 - int(offsets[int(np.argmax(fit))])]
        if not steady or self.origin is None:
            self.period, self.origin = period, beat
            return
        # in step already: ease the grid toward the hits, so it doesn't jitter
        nearest = self.origin + round((beat - self.origin) / self.period) * self.period
        self.origin = nearest + 0.3 * (beat - nearest)
        self.period += 0.2 * (period - self.period)


class Analyzer:
    """Analyses the captured audio every HOP samples, in audio time, into:

    - levels: 48 log-spaced band levels, 0..1, for the spectrum ring
      (auto-gained so quiet and loud songs both read, smoothed to move calmly);
    - pulse: 0..1, jumping on hits and decaying between them, for the record.
      mode "hits" pulses on what stands out (drums, chords, accents); mode
      "notes" pulses on every note of the lead line, for songs carried by a
      melody that changes pitch without getting louder (a legato synth line).

    Both are kept for the last second and a half with timestamps, so the
    display can show them delayed to match the sound (see display_delay)."""

    BANDS = 48

    # Onsets: a region of the spectrum suddenly getting louder. Whole regions,
    # so a bass line moving between notes barely counts while a kick, a snare
    # or a piano chord does; weighted toward what's on top of the mix; and
    # judged against this song's last 1.5 s, so what keeps repeating in the
    # background fades out and what stands out pulses.
    REGION_SPLITS = (150, 500, 3000)      # Hz: lows | low-mids | mids | highs
    REGION_WEIGHT = (0.6, 0.7, 1.0, 0.2)  # treble low, so fast hi-hats don't make it twitch
    GATE_DB = -70.0                       # below this it's silence: no hits, statistics frozen
    PROMINENCE_DB = 20.0                  # regions this far below the loudest count less, down to 0

    # A hit is a local maximum (±3 hops, ±32 ms) at least 7 hops (75 ms) after
    # the last one. It shows at full size at once and decays from there.
    PRE_MAX, POST_MAX, REFRACTORY = 3, 3, 7
    WARM_UP = 1.5    # s after silence with pulses capped at half
    RELEASE = 0.14   # s, decay time constant
    HIT_CURVE = 1.5  # sizes are raised to this: strong hits stay full, weak ones shrink

    # Notes mode: new pitches appearing between 300 Hz and 5 kHz (above the
    # bass), each bin against its loudest of the last two hops, loud partials
    # counting most. Every clear one is a note: above 0.8 dB and half the
    # lead's typical note, at least 6 hops (64 ms) after the last, sized
    # against that typical note, with a quicker release so notes stay apart.
    NOTE_RANGE = (300, 5000)
    NOTE_FLOOR = 0.8
    NOTE_REFRACTORY = 6
    NOTE_RELEASE = 0.08

    # Vocals first: lead vocals sit in the centre of a stereo mix, between
    # 200 Hz and 5 kHz. Each bin there counts by how centred it is (alike in
    # both channels and as loud in each, smoothed over 30 ms); when the centre
    # holds enough of that range, someone's singing. While they sing, the
    # record swells with their voice, staying up through held notes and easing
    # down when they stop, and beats still push it further on top. A mono
    # song can't be told apart, so there it stays off.
    VOICE_RANGE = (200, 5000)
    VOICE_HOLD = 0.6                         # how far the voice alone swells it; beats add the rest
    VOICE_SPAN = 18.0                        # dB below the voice's recent peak that still counts
    VOICE_ATTACK, VOICE_RELEASE = 0.05, 0.3  # s: up with a phrase, easing down after it

    def __init__(self, rate=RATE, size=FFT_SIZE, fmin=35.0, fmax=15000.0):
        freqs = np.fft.rfftfreq(size, 1 / rate)
        edges = np.geomspace(fmin, fmax, self.BANDS + 1)
        centers = np.sqrt(edges[:-1] * edges[1:])
        # Each band averages the FFT bins inside it. Low bands narrower than
        # one bin interpolate between their two neighbours instead.
        self.weights = np.zeros((self.BANDS, len(freqs)))
        for b, (lo, hi) in enumerate(zip(edges[:-1], edges[1:])):
            inside = (freqs >= lo) & (freqs < hi)
            if inside.any():
                self.weights[b, inside] = 1 / inside.sum()
            else:
                i = np.searchsorted(freqs, centers[b])
                t = (centers[b] - freqs[i - 1]) / (freqs[i] - freqs[i - 1])
                self.weights[b, i - 1], self.weights[b, i] = 1 - t, t
        self.window = np.hanning(size).astype(np.float32)
        self.norm = (size / 4) ** 2  # a full-scale sine reads 0 dB
        self.tilt = 4.5 * np.log2(centers / 1000)  # lift the treble so it moves too
        region = np.digitize(centers, self.REGION_SPLITS)
        self.regions = [region == r for r in range(4)]
        # The same regions over FFT bins, for their typical (median) loudness:
        # held notes and voices are a few loud peaks with quiet gaps between,
        # drums are noise that fills the gaps, so a jump in the median is a drum
        # hit even under a singer (harmonic/percussive separation, Fitzgerald 2010).
        in_range = (freqs >= fmin) & (freqs < fmax)
        bin_region = np.digitize(freqs, self.REGION_SPLITS)
        self.region_bins = [np.flatnonzero(in_range & (bin_region == r)) for r in range(4)]
        self.percussive = True
        self.note_bins = (freqs >= self.NOTE_RANGE[0]) & (freqs < self.NOTE_RANGE[1])
        self.voice_bins = (freqs >= self.VOICE_RANGE[0]) & (freqs < self.VOICE_RANGE[1])
        self.mode = "hits"
        self.vocals_first = True
        self.beat = 0.0              # how much the record bounces on every beat, 0..1
        self.tempo = Tempo()

        self.levels = np.zeros(self.BANDS)
        self._ref = -40.0
        self._open = False           # silence gate
        self._opened_at = -1e9
        self._recent = np.zeros(4)   # each region's level a moment ago, dB
        self._recent_typical = np.zeros(4)  # and its typical (median) bin's
        self._mean = 0.0             # onset strength statistics over ~1.5 s
        self._var = 0.0
        self._odf = collections.deque(maxlen=16)   # (time, (hit z-score, note strength))
        self._note_prev = collections.deque(maxlen=2)
        self._notes = collections.deque(maxlen=60)  # recent notes' strengths
        self._centre = None                          # how centred each vocal-range bin is
        self._singing = 0.0                          # centred share of the vocal range
        self._singing_log = collections.deque(maxlen=1875)   # its last 20 s
        self._singing_low = 0.15                     # its usual level without a voice
        self._side = 0.0                             # side vs mid energy: is it stereo?
        self._mid = 1e-12
        self._voice_peak = None                      # the voice's recent loudest, dB
        self._swell = 0.0                            # how far the voice holds the record up
        self._swell_at = 0.0
        self._hop_count = 0
        self._last_hit = -1000
        self._env = 0.0
        self._env_at = 0.0
        self._pulses = collections.deque(maxlen=160)   # (time, pulse): 1.7 s
        self._level_log = collections.deque(maxlen=160)
        self._next = None            # sample number the next hop ends at
        self._clock = 0.0            # audio time of the newest hop

    # ---- feeding -------------------------------------------------------

    def process(self, capture, now, lookahead=False):
        """Analyses every hop captured since the last call. With `lookahead`
        (when the display is delayed anyway), hits are confirmed 3 hops later."""
        post = self.POST_MAX if lookahead else 0
        written, arrived = capture.position()
        if self._next is None or written - self._next > RATE // 4:
            self._next = written  # first call, or fell behind while hidden: start fresh
        while self._next <= written:
            hop_time = max(arrived - (written - self._next) / RATE, self._clock)
            self._hop(capture.read(self._next), hop_time, post)
            self._next += HOP
        # Paused streams stop sending data rather than sending silence, so
        # keep time moving with silent hops: the ring falls and the pulse ends.
        if now - arrived > 0.15:
            self._clock = max(self._clock, now - 0.5)
            silence = np.zeros((FFT_SIZE, 2), dtype=np.float32)
            while self._clock + HOP_TIME <= now:
                self._hop(silence, self._clock + HOP_TIME, post)

    @property
    def quiet(self):
        return float(self.levels.max()) < 0.01

    @property
    def release(self):
        return self.NOTE_RELEASE if self.mode == "notes" else self.RELEASE

    def pulse_at(self, t, hit_boost=0.0):
        """How far the record swells at time t: the voice and the bounce on
        every beat take it up to 1, and hits push it on from wherever that
        is, up to 1 + hit_boost for a full one, so they stand out from the
        steadier motion under them."""
        hold = hit = 0.0
        for at, voice, env in reversed(self._pulses):
            if at <= t:  # (the hit decaying on from the hop before t)
                hold, hit = voice, env * math.exp(-(t - at) / self.release)
                break
        beat = self.beat * self.tempo.bounce(t) if self.beat else 0.0
        base = 1 - (1 - hold) * (1 - beat)
        return base + hit * (1 - base + hit_boost)

    def levels_at(self, t):
        for at, levels in reversed(self._level_log):
            if at <= t:
                return levels
        return self._level_log[0][1] if self._level_log else self.levels

    # ---- analysis ------------------------------------------------------

    def _hop(self, samples, t, post):
        self._clock = t
        self._hop_count += 1
        left = np.fft.rfft(samples[:, 0] * self.window)
        right = np.fft.rfft(samples[:, 1] * self.window)
        spec = np.abs((left + right) / 2) ** 2 / self.norm  # the mono mix
        db = 10 * np.log10(self.weights @ spec + 1e-12) + self.tilt
        self._update_levels(db)
        self._level_log.append((t, self.levels.copy()))
        audible = 10 * math.log10(spec.sum() + 1e-12) >= self.GATE_DB
        loudness, singing = self._voice(left, right) if audible else (None, 0.0)
        z = self._onset(spec, db, t, singing)
        self.tempo.add(t, z)
        if z is None:  # silence: the next note starts from scratch
            self._note_prev.clear()
        note = self._note(spec) if z is not None else None
        self._odf.append((t, (z, note, loudness, singing)))
        self._pick(post)

    def _update_levels(self, db):
        # The loudest band sets the scale: rise fast, fall at 6 dB/s, and never
        # boost near-silence into noise.
        peak = db.max()
        if peak > self._ref:
            self._ref += (peak - self._ref) * min(1.0, HOP_TIME * 20)
        else:
            self._ref -= min(self._ref - peak, 6 * HOP_TIME)
        self._ref = max(self._ref, -55.0)
        target = np.clip((db - self._ref + 42) / 42, 0, 1) ** 1.6
        rise, fall = 1 - math.exp(-HOP_TIME / 0.06), 1 - math.exp(-HOP_TIME / 0.3)
        self.levels += (target - self.levels) * np.where(target > self.levels, rise, fall)

    def _onset(self, spec, db, t, singing=0.0):
        """How unusual this hop's onset is for the song (a z-score), or None in silence.
        While someone's singing, drums are also found by how they fill in the
        gaps between the voice's harmonics."""
        if 10 * math.log10(spec.sum() + 1e-12) < self.GATE_DB:
            self._open = False
            return None
        power = 10 ** (db / 10)
        region = np.array([10 * math.log10(power[m].sum() + 1e-12) for m in self.regions])
        region = np.maximum(region, self._ref - 42)
        typical = np.array([10 * math.log10(np.median(spec[b]) * len(b) + 1e-12) for b in self.region_bins])
        typical = np.maximum(typical, region - 20)  # only broadband sound gets near the total
        if not self._open:  # sound again: start from here, not from the silence
            self._open, self._opened_at = True, t
            self._recent = region.copy()
            self._recent_typical = typical.copy()
        follow = 1 - math.exp(-HOP_TIME / 0.08)
        jump = np.clip(region - self._recent, 0.0, 24.0)
        self._recent += (region - self._recent) * follow
        drum = np.clip(typical - self._recent_typical, 0.0, 24.0)
        self._recent_typical += (typical - self._recent_typical) * follow
        if self.percussive and singing > 0:
            # A drum is broadband: the mids and the highs both fill in at once.
            # (Bass spill only lifts the low-mids, hi-hats only the highs.)
            hit = min(drum[2], drum[3]) * singing
            jump[2:] = np.maximum(jump[2:], hit)
        span = self.PROMINENCE_DB
        on_top = np.clip((region - region.max() + span) / span, 0.0, 1.0)
        onset = float(np.sum(jump * self.REGION_WEIGHT * on_top))
        a = 1 - math.exp(-HOP_TIME / 1.5)
        self._mean += (onset - self._mean) * a
        self._var += ((onset - self._mean) ** 2 - self._var) * a
        return (onset - self._mean) / (math.sqrt(self._var) + 0.5)

    def _note(self, spec):
        """How strongly new pitches appeared in the lead's range this hop, dB."""
        mag = np.sqrt(spec[self.note_bins])
        logmag = np.maximum(20 * np.log10(mag + 1e-9), -80.0)
        if not self._note_prev:
            self._note_prev.append(logmag)
        reference = np.max(self._note_prev, axis=0)
        self._note_prev.append(logmag)
        return float(np.maximum(logmag - reference, 0.0) @ mag / (mag.sum() + 1e-12))

    def _voice(self, left, right):
        """(the voice's loudness in dB, how much someone's singing 0..1), from
        the centre of the stereo mix."""
        scale = self.norm ** 0.5
        l, r = left[self.voice_bins] / scale, right[self.voice_bins] / scale
        mid = np.abs(l + r) / 2
        alike = 2 * np.abs(l * np.conj(r)) / (np.abs(l) ** 2 + np.abs(r) ** 2 + 1e-12)
        even = 1 - np.abs(np.abs(l) - np.abs(r)) / (np.abs(l) + np.abs(r) + 1e-12)
        centre = alike ** 8 * even ** 4
        self._centre = centre if self._centre is None else \
            self._centre + (centre - self._centre) * (1 - math.exp(-HOP_TIME / 0.03))
        a = 1 - math.exp(-HOP_TIME / 8.0)
        self._side += (float(np.sum(np.abs(l - r) ** 2)) - self._side) * a
        self._mid += (float(np.sum(np.abs(l + r) ** 2)) - self._mid) * a

        weight = mid * self._centre
        share = float((weight ** 2).sum() / ((mid ** 2).sum() + 1e-12))
        tau = 0.06 if share > self._singing else 0.4  # on quickly, off slowly
        self._singing += (share - self._singing) * (1 - math.exp(-HOP_TIME / tau))
        self._singing_log.append(self._singing)
        if self._hop_count % 10 == 0 and len(self._singing_log) > 200:
            self._singing_low = max(0.1, float(np.percentile(self._singing_log, 20)))
        stereo = self._side / self._mid > 0.005
        singing = min(1.0, max(0.0, (self._singing - self._singing_low - 0.06) / 0.10)) if stereo else 0.0
        return 10 * math.log10(float((weight ** 2).sum()) + 1e-12), singing

    def _pick(self, post):
        """Judges the hop `post` hops back, and records the pulse at its time."""
        c = len(self._odf) - 1 - post
        if c < self.PRE_MAX:
            return
        t, (z, note, loudness, singing) = self._odf[c]
        hop = self._hop_count - 1 - post
        notes = self.mode == "notes"
        value = note if notes else z
        size = 0.0
        if value is not None:
            if notes:
                typical = float(np.percentile(self._notes, 75)) if len(self._notes) >= 8 else 2.0
                over = value > max(self.NOTE_FLOOR, 0.5 * typical)
            else:
                over = value > 0.8
            gap = self.NOTE_REFRACTORY if notes else self.REFRACTORY
            if over and hop - self._last_hit >= gap:
                around = [v[1 if notes else 0] for _, v in list(self._odf)[c - self.PRE_MAX:]]
                if value >= max(a for a in around if a is not None):
                    self._last_hit = hop
                    if notes:
                        self._notes.append(value)
                        size = min(1.0, value / (1.3 * typical))
                    else:
                        size = min(1.0, (value - 0.8) / 1.2)
                    if t - self._opened_at < self.WARM_UP:
                        size = min(size, 0.5)
        size = size ** self.HIT_CURVE
        self._env = max(self._env * math.exp(-(t - self._env_at) / self.release), size)
        self._env_at = t
        # The voice holds the record up; beats push it the rest of the way.
        hold = self.VOICE_HOLD * self._voice_swell(t, loudness, singing)
        self._pulses.append((t, hold, self._env))

    def _voice_swell(self, t, loudness, singing):
        """How far the voice holds the record up at time t, 0..1: its loudness
        against its recent peak, only while someone's singing."""
        dt = min(max(t - self._swell_at, 0.0), 0.1)
        self._swell_at = t
        target = 0.0
        if self.vocals_first and loudness is not None and singing > 0:
            if self._voice_peak is None or loudness > self._voice_peak:
                self._voice_peak = loudness
            level = (loudness - self._voice_peak + self.VOICE_SPAN) / self.VOICE_SPAN
            target = singing * min(1.0, max(0.0, level))
        if self._voice_peak is not None:
            self._voice_peak -= 3.0 * dt  # the peak slowly forgets, so a quieter song still reads
        tau = self.VOICE_ATTACK if target > self._swell else self.VOICE_RELEASE
        self._swell += (target - self._swell) * (1 - math.exp(-dt / tau))
        return self._swell
