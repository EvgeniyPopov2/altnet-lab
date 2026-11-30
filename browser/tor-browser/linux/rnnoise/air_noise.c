/* Моно PCM16, 48 кГц. Модель и история принадлежат одному микрофону. */
#include <stdint.h>
#include <stdlib.h>
#include <math.h>
#include <string.h>
#include "rnnoise.h"

#define EXPORT __attribute__((visibility("default")))
enum { FRAME = 480 };
typedef struct {
    DenoiseState *model;
    int16_t dry[2][FRAME];
    unsigned index;
    unsigned speech_hold;
    float gain;
} AirNoise;

EXPORT AirNoise *air_noise_create(void) {
    if (rnnoise_get_frame_size() != FRAME) return NULL;
    AirNoise *n = calloc(1, sizeof(*n));
    if (n && !(n->model = rnnoise_create(NULL))) {
        free(n);
        return NULL;
    }
    if (n) n->gain = 1.f;
    return n;
}

EXPORT void air_noise_process(AirNoise *n, const int16_t *src, int16_t *dst, int balanced) {
    float pcm[FRAME];
    for (int i = 0; i < FRAME; ++i) pcm[i] = src[i];
    float speech = rnnoise_process_frame(n->model, pcm, pcm);
    float initial_gain = n->gain;
    if (!balanced) {
        /* Keep consonants after the last voiced frame. When the model hears only
           background, soften keyboard transients that survive the spectral filter. */
        if (speech >= .78f) n->speech_hold = 12;
        else if (n->speech_hold) --n->speech_hold;
        float confidence = fminf(1.f, fmaxf(0.f, (speech - .52f) / .26f));
        float target = n->speech_hold ? 1.f : .22f + .78f * confidence;
        n->gain = target >= initial_gain ? target : initial_gain + .18f * (target - initial_gain);
    }
    /* RNNoise 0.2 синтезирует звук с задержкой двух окон по 10 мс. */
    for (int i = 0; i < FRAME; ++i) {
        float gain = initial_gain + (n->gain - initial_gain) * ((i + 1.f) / FRAME);
        float sample = balanced ? .88f * pcm[i] + .12f * n->dry[n->index][i] : pcm[i] * gain;
        dst[i] = (int16_t)lrintf(fminf(32767.f, fmaxf(-32768.f, sample)));
    }
    memcpy(n->dry[n->index], src, sizeof(n->dry[0]));
    n->index ^= 1;
}

EXPORT void air_noise_destroy(AirNoise *n) {
    if (n) {
        rnnoise_destroy(n->model);
        memset(n->dry, 0, sizeof(n->dry));
        free(n);
    }
}
