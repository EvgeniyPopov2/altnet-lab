/* Моно PCM16, 48 кГц. Модель и история принадлежат одному микрофону. */
#include <stdint.h>
#include <stdlib.h>
#include <math.h>
#include <string.h>
#include "air-noise-vad-rnnoise.h"

#define EXPORT __attribute__((visibility("default")))
enum { FRAME = 480 };
typedef struct {
    DenoiseState *model;
    int16_t dry[2][FRAME];
    unsigned index;
    unsigned speech_hold;
    float gain;
    double qa[10];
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
    /* QA-only readback. The original PCM decision and result above are untouched. */
    double source_e = 0., model_e = 0., dry_e = 0., dot = 0., output_e = 0.;
    for (int i = 0; i < FRAME; ++i) {
        double source = src[i], model = pcm[i], dry = n->dry[n->index][i];
        source_e += source * source;
        model_e += model * model;
        dry_e += dry * dry;
        dot += model * dry;
        output_e += (double)dst[i] * dst[i];
    }
    n->qa[0] = speech;
    n->qa[1] = n->speech_hold;
    n->qa[2] = initial_gain;
    n->qa[3] = n->gain;
    n->qa[4] = sqrt(source_e / FRAME);
    n->qa[5] = sqrt(model_e / FRAME);
    n->qa[6] = sqrt(dry_e / FRAME);
    n->qa[7] = model_e > 0. && dry_e > 0. ? dot / sqrt(model_e * dry_e) : 0.;
    n->qa[8] = sqrt(output_e / FRAME);
    n->qa[9] = dry_e > 0. ? dot / dry_e : 0.;
    memcpy(n->dry[n->index], src, sizeof(n->dry[0]));
    n->index ^= 1;
}

/* Exactly ten numeric values from the latest 10ms call; no audio or identity. */
EXPORT void air_noise_last(AirNoise *n, double *out) {
    memcpy(out, n->qa, sizeof(n->qa));
}

EXPORT void air_noise_destroy(AirNoise *n) {
    if (n) {
        rnnoise_destroy(n->model);
        memset(n->dry, 0, sizeof(n->dry));
        free(n);
    }
}
