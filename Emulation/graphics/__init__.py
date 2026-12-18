"""Selectable testbench graphics profiles for the STOCK configuration (K706 NEXT, W-33).

STOCK_MALI is the original, unmodified graphics stack (negative control: no GPU model, Mali cannot start).
STOCK_SWIFTSHADER is a documented testbench adaptation: a disposable copy-on-write layer adds the 64-bit
SwiftShader EGL/GLES libraries of the official Android 10 arm64 emulator image to a grown copy of the original
vendor file system and selects them with ro.hardware.egl. Kernel, SurfaceFlinger, Mali gralloc, the UNISOC HWC,
display drivers and every original file are left byte-identical. See profiles.py for the exact change set.
"""
