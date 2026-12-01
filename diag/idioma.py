"""Compara formas de travar o idioma da Thalita Multilingual e mede o idioma de cada frase com Whisper."""
import asyncio, json, os, sys, time
from collections import Counter
import edge_tts
from edge_tts import communicate as C
from faster_whisper import WhisperModel
import subprocess, numpy as np

def decode_audio(f, sampling_rate=16000):
    raw = subprocess.run([__import__('imageio_ffmpeg').get_ffmpeg_exe(),'-loglevel','error','-i',f,'-f','f32le','-ac','1','-ar',str(sampling_rate),'-'],capture_output=True,check=True).stdout
    return np.frombuffer(raw, np.float32)

texto = open("diag/amostra.txt", encoding="utf-8").read()
orig = C.mkssml

def ssml_com(lang_speak="en-US", wrap=False):
    def f(tc, esc):
        if isinstance(esc, bytes): esc = esc.decode()
        corpo = f"<lang xml:lang='pt-BR'>{esc}</lang>" if wrap else esc
        return (f"<speak version='1.0' xmlns='http://www.w3.org/2001/10/synthesis' xml:lang='{lang_speak}'>"
                f"<voice name='{tc.voice}'><prosody pitch='{tc.pitch}' rate='{tc.rate}' volume='{tc.volume}'>"
                f"{corpo}</prosody></voice></speak>")
    return f

VARIANTES = {
    "A_padrao": ("pt-BR-ThalitaMultilingualNeural", orig),
    "B_speak_ptBR": ("pt-BR-ThalitaMultilingualNeural", ssml_com("pt-BR")),
    "C_lang_ptBR": ("pt-BR-ThalitaMultilingualNeural", ssml_com("pt-BR", wrap=True)),
    "D_francisca": ("pt-BR-FranciscaNeural", orig),
}

async def sintetiza(nome, voz, fn):
    C.mkssml = fn
    frases, buf = [], bytearray()
    try:
        async for ch in edge_tts.Communicate(texto, voz, boundary="SentenceBoundary").stream():
            if ch["type"] == "audio": buf += ch["data"]
            else: frases.append((ch["text"], ch["offset"] / 1e7, (ch["offset"] + ch["duration"]) / 1e7))
    except Exception as e:
        print(f"{nome}: ERRO {type(e).__name__}: {e}", flush=True); return None
    finally:
        C.mkssml = orig
    open(f"{nome}.mp3", "wb").write(buf)
    return frases

modelo = WhisperModel("small", device="cpu", compute_type="int8")

async def main():
    for nome, (voz, fn) in VARIANTES.items():
        fr = await sintetiza(nome, voz, fn)
        if not fr: continue
        audio = decode_audio(f"{nome}.mp3", sampling_rate=16000)
        cont, ruins = Counter(), []
        for tx, a, b in fr:
            clip = audio[int(a * 16000): int(b * 16000)]
            if len(clip) < 16000 * 0.7: continue
            segs, info = modelo.transcribe(clip, beam_size=1, without_timestamps=True)
            ouvido = " ".join(s.text for s in segs).strip()
            cont[info.language] += 1
            if info.language != "pt": ruins.append(f"   [{info.language} {info.language_probability:.2f}] {tx[:70]!r} → {ouvido[:70]!r}")
        print(f"\n### {nome}: {dict(cont)}  ({len(audio)/16000:.0f}s de áudio)", flush=True)
        print("\n".join(ruins[:25]), flush=True)

asyncio.run(main())
