/* Минимальные публичные объявления ABI RNNoise, без модели или реализации. */
typedef struct DenoiseState DenoiseState;
typedef struct RNNModel RNNModel;
int rnnoise_get_frame_size(void);
DenoiseState *rnnoise_create(RNNModel *model);
void rnnoise_destroy(DenoiseState *state);
float rnnoise_process_frame(DenoiseState *state, float *out, const float *in);
