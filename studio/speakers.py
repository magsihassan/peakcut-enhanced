"""New: who is talking, so each person's caption words can be drawn in their own colour.

Two small models do it, both on this machine: one finds where voices start and stop, the other tells one voice
from another. They are downloaded once, by themselves, the first time a clip asks for speaker colours (about
33 MB), next to the speech model. Like the speech model, each is downloaded under a temporary name and moved into
place only when it is whole, so a download that was cut off never leaves half a model behind."""
import shutil
import subprocess
import tarfile
import threading
import urllib.request

import numpy as np

from . import config
from .media import NO_WINDOW

BASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
SEG_URL = f"{BASE}/speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2"
SEG_IN_TAR = "sherpa-onnx-pyannote-segmentation-3-0/model.onnx"
EMB_NAME = "wespeaker_en_voxceleb_resnet34_LM.onnx"
EMB_URL = f"{BASE}/speaker-recongition-models/{EMB_NAME}"       # (the release really is spelled "recongition")
DIR = config.MODELS_DIR / "speakers"
SEG = DIR / "segmentation.onnx"
EMB = DIR / EMB_NAME

RATE = 16000
THRESHOLD = 0.6           # how different two voices must be to count as two people (higher: fewer people)
MOST = 4                  # people told apart in one clip; a fifth gets the first one's colour again
SHORTEST = 2.0            # seconds: a clip shorter than this is not worth asking

_dl_lock = threading.Lock()
_run_lock = threading.Lock()
_made = {"sd": None}


def ready() -> bool:
    return SEG.is_file() and EMB.is_file()


def _fetch(url, dest):
    tmp = dest.with_name(dest.name + ".download")
    try:
        urllib.request.urlretrieve(url, tmp)
        tmp.replace(dest)
    finally:
        tmp.unlink(missing_ok=True)


def ensure() -> None:
    """Make sure both models are here, downloading what is missing. One download at a time."""
    if ready():
        return
    with _dl_lock:
        if ready():
            return
        DIR.mkdir(parents=True, exist_ok=True)
        try:
            if not SEG.is_file():
                tar = DIR / "segmentation.tar.bz2"
                _fetch(SEG_URL, tar)
                try:
                    with tarfile.open(tar, "r:bz2") as t:
                        m = t.getmember(SEG_IN_TAR)
                        if not m.isfile():
                            raise OSError("the download did not contain the model")
                        part = SEG.with_name(SEG.name + ".unpacking")
                        with t.extractfile(m) as f, open(part, "wb") as out:
                            shutil.copyfileobj(f, out)
                        part.replace(SEG)
                finally:
                    tar.unlink(missing_ok=True)
            if not EMB.is_file():
                _fetch(EMB_URL, EMB)
        except Exception as e:  # noqa: BLE001
            raise RuntimeError("PeakCut couldn't download the models that tell voices apart (about 33 MB, needed "
                               "once). Check the internet connection, then make the clip again.") from e


def _diarizer():
    """The speaker finder, made once. The speech library is loaded the same careful way as for speech to text."""
    if _made["sd"] is None:
        from .transcribe import _sherpa
        so = _sherpa()
        cfg = so.OfflineSpeakerDiarizationConfig(
            segmentation=so.OfflineSpeakerSegmentationModelConfig(
                pyannote=so.OfflineSpeakerSegmentationPyannoteModelConfig(model=str(SEG)), num_threads=2),
            embedding=so.SpeakerEmbeddingExtractorConfig(model=str(EMB), num_threads=2),
            clustering=so.FastClusteringConfig(num_clusters=-1, threshold=THRESHOLD),
            min_duration_on=0.3, min_duration_off=0.5)
        _made["sd"] = so.OfflineSpeakerDiarization(cfg)
    return _made["sd"]


def _audio(src, start, end) -> np.ndarray:
    """The clip's sound as 16 kHz mono numbers, straight from the video."""
    p = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{max(0.0, start):.3f}", "-t", f"{max(0.1, end - start):.3f}",
                        "-i", str(src), "-vn", "-ac", "1", "-ar", str(RATE), "-f", "f32le", "-"],
                       capture_output=True, timeout=300, creationflags=NO_WINDOW)
    if p.returncode != 0:
        raise RuntimeError("Couldn't read the clip's sound.")
    return np.frombuffer(p.stdout, dtype=np.float32).copy()


def find_in(audio: np.ndarray) -> list:
    """[(from, to, person)] in seconds of this sound, people numbered from 0."""
    if len(audio) < SHORTEST * RATE:
        return []
    ensure()
    with _run_lock:                      # one at a time: the finder is shared
        res = _diarizer().process(np.ascontiguousarray(audio, dtype=np.float32)).sort_by_start_time()
    return [(round(float(r.start), 2), round(float(r.end), 2), int(r.speaker)) for r in res]


def find(src, start, end) -> list:
    """[(from, to, person)] in the video's own seconds, for the stretch from start to end."""
    return [(round(a + start, 2), round(b + start, 2), k) for a, b, k in find_in(_audio(src, start, end))]


def tag(words, segs) -> list:
    """The words, each with `spk`: who said it (0 for the first person heard, 1 for the next...). A word that falls
    between stretches goes to the nearest one. With only one person, the words come back as they were."""
    if not words or not segs:
        return words

    def who(w):
        best = max(segs, key=lambda s: min(w["e"], s[1]) - max(w["s"], s[0]))
        if min(w["e"], best[1]) - max(w["s"], best[0]) > 0:
            return best[2]
        mid = (w["s"] + w["e"]) / 2
        return min(segs, key=lambda s: min(abs(mid - s[0]), abs(mid - s[1])))[2]

    raw = [who(w) for w in words]
    order = {}
    for k in raw:                        # numbered by who speaks first, so the first voice keeps the usual colour
        order.setdefault(k, len(order))
    if len(order) < 2:
        return words
    return [dict(w, spk=order[k] % MOST) for w, k in zip(words, raw)]
