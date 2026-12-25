From https://github.com/kgoba/ft8_lib, commit 9fec6ca, MIT licence (LICENSE).
Only the message, error correction and synchronisation code is here. Two
changes in message.c: LOG_LEVEL is not defined, because printing stops the DSP,
and stpcpy() is replaced, because it is not in C99.
tests/ft8 holds two of its recordings with what WSJT-X decoded from them.
