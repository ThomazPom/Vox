#!/usr/bin/python3 -I
"""Test microphone levels and replay the sample locally."""


import math
import subprocess as sp
import sys

import numpy as np


RATE = 16000
FORMAT = ["--raw", "--format=s16le", "--channels=1", "--rate=16000"]


def levels(pcm):
    samples = np.frombuffer(pcm, dtype="<i2").astype(float) / 32768
    seconds = samples.reshape(10, RATE)
    power = np.mean(seconds ** 2, axis=1)
    quiet = power[1]
    voice = max(power[2:7])
    end = power[-1]
    def db(p):
        return f"{10 * math.log10(p):.1f} dBFS" if p else "digital silence"
    print(f"Background: {db(quiet)} · loudest second of speech: {db(voice)} · end: {db(end)}")
    if voice > quiet > 0:
        print(f"Speech to background difference: {10 * math.log10(voice / quiet):.1f} dB (estimation).")
    else:
        print("No measurable difference. Check your microphone and pauses.")


def record():
    with sp.Popen(["parec", *FORMAT, "--latency-msec=50"], stdout=sp.PIPE) as mic:
        data = bytearray()
        try:
            for label, seconds in [("Silence", 2), ("Speak for five seconds", 5),
                                   ("Silence", 3)]:
                for n in range(seconds, 0, -1):
                    print(f"\r● {label} : {n} s   ", end="", flush=True)
                    block = mic.stdout.read(RATE * 2)
                    if len(block) != RATE * 2:
                        raise RuntimeError("Microphone unavailable")
                    data.extend(block)
                print()
        finally:
            mic.terminate()
    return data


def main():
    print("MIC TEST · 10 s · no transcription or delivery")
    print("2 s of silence → 5 s of speech → 3 s of silence.")
    print("Automatic playback at current volume. Ctrl+C to exit.")
    while input("Enter to record · q to quit: ").strip() == "":
        pcm = record()
        levels(pcm)
        while True:
            print("▶ Playback — test microphone closed.")
            sp.run(["paplay", *FORMAT], input=pcm, check=True)
            choice = input("Enter: replay · r: retry · q: quit: ").strip().lower()
            if choice:
                break
        del pcm
        if choice != "r":
            break


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        sys.exit(0)
