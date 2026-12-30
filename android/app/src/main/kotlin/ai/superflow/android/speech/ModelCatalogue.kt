package ai.superflow.android.speech

import ai.superflow.android.core.ModelDescriptor
import ai.superflow.android.core.ModelFile

/**
 * The speech models that SuperFlow offers. Each address names one exact version, and the SHA-256
 * makes sure that the phone gets the same file that was tested.
 */
object ModelCatalogue {
  // How a model works. SherpaRecognizer needs to know this.
  const val MOONSHINE = "sherpa-onnx/moonshine"
  const val WHISPER = "sherpa-onnx/whisper"
  const val TRANSDUCER = "sherpa-onnx/transducer"

  // The names that the files get on the phone. The first three also keep the ending of their format,
  // because sherpa-onnx cannot read an .ort file without it.
  const val ENCODER = "encoder"
  const val DECODER = "decoder"
  const val JOINER = "joiner"
  const val TOKENS = "tokens.txt"
  const val SPEECH_DETECTOR = "silero_vad.onnx"

  /** Every model comes with it, so that whoever can dictate can also use the automatic stop. */
  private val speechDetector =
    ModelFile(
      name = SPEECH_DETECTOR,
      url = file("csukuangfj/vad", "fba88cd2e921609e7675c3aaf51e0b9b295da4bc", "silero_vad_v5.onnx"),
      sizeBytes = 2_313_101,
      sha256 = "6b99cbfd39246b6706f98ec13c7c50c6b299181f2474fa05cbc8046acc274396",
    )

  // The memory is what the app took on top of its own after 75 s of speech, measured with version
  // 2.0.4 of sherpa-onnx on an x86_64 emulator with Android 15.
  val models: List<ModelDescriptor> =
    listOf(
      model(
        id = "moonshine-tiny-int8",
        name = "Moonshine Tiny",
        engine = MOONSHINE,
        languages = "en",
        ramMb = 300,
        repo = "csukuangfj2/sherpa-onnx-moonshine-tiny-en-quantized-2026-02-27",
        revision = "d1e6c30921780b8508d04b492dfb3ce8a51605d4",
        Part("$ENCODER.ort", "encoder_model.ort", 13_281_600, "94e90a4654fc45cdfedb77c4c08e1739f48862998e58fada384b25118134f221"),
        Part("$DECODER.ort", "decoder_model_merged.ort", 30_412_256, "cf524c4862d36e9e5ab032eddc73637efd822d70e868ac575cf1a46e1e4708a0"),
        Part(TOKENS, "tokens.txt", 549_350, "2870d843e14c1e187bf1913a521562a63b53933814bd7f2145120468f494a049"),
      ),
      model(
        id = "moonshine-base-int8",
        name = "Moonshine Base",
        engine = MOONSHINE,
        languages = "en",
        ramMb = 400,
        repo = "csukuangfj2/sherpa-onnx-moonshine-base-en-quantized-2026-02-27",
        revision = "8f4d6c58c03d40bcea40043bb7120a878f2bbef6",
        Part("$ENCODER.ort", "encoder_model.ort", 31_326_816, "7c66495948d0d08ec1af454cd4b5514862ae6511e94712a60e6d83eaec8dc8cf"),
        Part("$DECODER.ort", "decoder_model_merged.ort", 109_424_400, "d9d7b333af34bc552580576ddcf248a1c6c839e0d3b43b09afb9376ed009899d"),
        Part(TOKENS, "tokens.txt", 549_350, "2870d843e14c1e187bf1913a521562a63b53933814bd7f2145120468f494a049"),
      ),
      model(
        id = "whisper-base-int8",
        name = "Whisper Base",
        engine = WHISPER,
        languages =
          "en zh de es ru ko fr ja pt tr pl ca nl ar sv it id hi fi vi he uk el ms cs ro da hu ta no th ur hr bg lt " +
            "la mi ml cy sk te fa lv bn sr az sl kn et mk br eu is hy ne mn bs kk sq sw gl mr pa si km sn yo so af " +
            "oc ka be tg sd gu am yi lo uz fo ht ps tk nn mt sa lb my bo tl mg as tt haw ln ha ba jw su",
        ramMb = 700,
        repo = "csukuangfj/sherpa-onnx-whisper-base",
        revision = "bb53ee204431c90d314c1cc08d28d23e5b7927cc",
        Part("$ENCODER.onnx", "base-encoder.int8.onnx", 29_120_534, "0b8fb1304b6109976038efff5ace81720e00386f3ff6b54ee8c75291ca0a1e11"),
        Part("$DECODER.onnx", "base-decoder.int8.onnx", 130_672_026, "9759d217388a01b3a4c7c15533201067b48ae819c4daafc8624e64b9409dc02d"),
        Part(TOKENS, "base-tokens.txt", 816_730, "b34b360dbb493e781e479794586d661700670d65564001f23024971d1f2fa126"),
      ),
      model(
        id = "parakeet-tdt-0.6b-int8",
        name = "Parakeet TDT 0.6B v3",
        engine = TRANSDUCER,
        languages = "en bg hr cs da nl et fi fr de el hu it lv lt mt pl pt ro sk sl es sv ru uk",
        ramMb = 1200,
        repo = "csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8",
        revision = "1b9656b62082e659d631466eedad15e7fa75b2e0",
        Part("$ENCODER.onnx", "encoder.int8.onnx", 653_312_901, "75746d7d8c3c386eb12e4a853f97bc821c577f2635aba078777ed3466c5dfd2f"),
        Part("$DECODER.onnx", "decoder.int8.onnx", 11_845_274, "0222a86147299d4dee90edf95b6d13827edb42ad8b7c9cf0b2582f030937c0b5"),
        Part("$JOINER.onnx", "joiner.int8.onnx", 6_355_277, "cbd02f3696e9944970111fb439d9c3fd365a80374565f13f2b9c7007d253fc98"),
        Part(TOKENS, "tokens.txt", 93_939, "d58544679ea4bc6ac563d1f545eb7d474bd6cfa467f0a6e2c1dc1c7d37e3c35d"),
      ),
    )

  /** Who made a model, and its license. CC BY 4.0 asks that the app shows this. */
  val credits: Map<String, String> =
    mapOf(
      "moonshine-tiny-int8" to "Made by Moonshine AI. MIT license.",
      "moonshine-base-int8" to "Made by Moonshine AI. MIT license.",
      "whisper-base-int8" to "Made by OpenAI. MIT license.",
      "parakeet-tdt-0.6b-int8" to "Made by NVIDIA. CC BY 4.0 license. Converted to int8 ONNX.",
    )

  private class Part(val name: String, val source: String, val size: Long, val sha256: String)

  private fun model(
    id: String,
    name: String,
    engine: String,
    languages: String,
    ramMb: Int,
    repo: String,
    revision: String,
    vararg parts: Part,
  ) =
    ModelDescriptor(
      id = id,
      name = name,
      engine = engine,
      languages = languages.split(' '),
      estimatedRamMb = ramMb,
      files = parts.map { ModelFile(it.name, file(repo, revision, it.source), it.size, it.sha256) } + speechDetector,
      recommended = id == "moonshine-base-int8",
    )

  private fun file(repo: String, revision: String, name: String) =
    "https://huggingface.co/$repo/resolve/$revision/$name"
}
