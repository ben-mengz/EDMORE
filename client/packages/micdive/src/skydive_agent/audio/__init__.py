"""7x24 streaming VAD (Silero ONNX + Energy fallback), speech recognition, and mic capture."""
from .asr import ASREvent, FastASR, HttpFastASR, MockASR, WebSocketStreamingASR, make_asr, pcm_to_wav
from .mic import iter_microphone_pcm16, iter_wav_pcm16, list_input_devices, run_voice_client
from .vad import EnergyVAD, SileroVAD, StreamingVAD, VADEvent, make_vad, rms_dbfs

__all__ = [
    "ASREvent",
    "EnergyVAD",
    "FastASR",
    "HttpFastASR",
    "MockASR",
    "SileroVAD",
    "StreamingVAD",
    "VADEvent",
    "WebSocketStreamingASR",
    "iter_microphone_pcm16",
    "iter_wav_pcm16",
    "list_input_devices",
    "make_asr",
    "make_vad",
    "pcm_to_wav",
    "rms_dbfs",
    "run_voice_client",
]
