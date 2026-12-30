# Targeted R8 keep rules for SuperFlow Android (r8-analyzer compliant — avoid broad package keeps).

# Keep sherpa-onnx JNI classes and native callbacks used across C++/Java boundary.
-keep class com.k2fsa.sherpa.onnx.** {
    native <methods>;
    <fields>;
    <init>(...);
}

# Keep Kotlin serialization generated companions for Navigation 3 route keys.
-keepattributes *Annotation*, InnerClasses
-keepclassmembers class ai.superflow.android.** {
    kotlinx.serialization.KSerializer serializer(...);
}
