# Privacy Policy — SuperFlow for Android

**Effective Date:** December 29, 2026

SuperFlow ("the App") is a 100% offline, privacy-first voice dictation keyboard and floating dictation assistant.

## 1. Data We Collect or Transmit
**None.** SuperFlow does not collect, transmit, sell, or share any personal data, voice recordings, transcribed text, usage analytics, or crash reports.

## 2. On-Device Audio & Text Processing
- **Microphone (`RECORD_AUDIO`):** Audio is captured only when you explicitly tap the microphone button in the SuperFlow Voice keyboard or optional floating bubble. Audio is processed strictly in-memory on your device by the local `sherpa-onnx` speech model and is never uploaded or written to external servers.
- **Dictation History, Dictionary & Snippets:** Stored exclusively on your device inside app-private storage (Room / DataStore). Android cloud backup and device-to-device transfer are explicitly disabled (`allowBackup="false"`, `dataExtractionRules` excluded).
- **Password & Incognito Fields:** SuperFlow disables voice dictation inside password fields and skips saving dictation history when an app requests incognito / no-personalized-learning mode (`IME_FLAG_NO_PERSONALIZED_LEARNING`).

## 3. Optional Model Downloads
When you choose to download a speech model inside the **Models** screen, the App connects directly over HTTPS to Hugging Face (`huggingface.co`) to fetch the model files and verifies their SHA-256 checksums locally before use. No user identifiers or audio are sent.

## 4. Permissions Used
- `RECORD_AUDIO` — Captures speech on tap for on-device transcription.
- `INTERNET` — Downloads user-selected open-source speech models from Hugging Face.
- `SYSTEM_ALERT_WINDOW` & `FOREGROUND_SERVICE_MICROPHONE` (optional) — Powers the opt-in floating mic bubble when enabled by the user.

## 5. Your Control
You can delete individual dictations, clear downloaded models, revoke permissions in Android Settings, or uninstall the App at any time to permanently erase all local data.

## 6. Contact
Questions or privacy requests: open an issue at https://github.com/ChrisD-7/superflow-dev or contact the publisher listed on Google Play.
