-keepattributes *Annotation*, InnerClasses
-dontnote kotlinx.serialization.AnnotationsKt
-keepclassmembers class kotlinx.serialization.json.** { *** Companion; }
-keepclasseswithmembers class kotlinx.serialization.json.** { kotlinx.serialization.KSerializer serializer(...); }
-keep,includedescriptorclasses class com.neuraldeck.chat.**$$serializer { *; }
-keepclassmembers class com.neuraldeck.chat.** { *** Companion; }
-keepclasseswithmembers class com.neuraldeck.chat.** { kotlinx.serialization.KSerializer serializer(...); }

# The run_javascript sandbox exposes nd.done() to the WebView via @JavascriptInterface;
# R8 must keep those methods and their names.
-keepclassmembers class * { @android.webkit.JavascriptInterface <methods>; }
-keepattributes JavascriptInterface
# Room entities are read back by column name; keep the data classes intact.
-keep class com.neuraldeck.chat.data.db.** { *; }

# Markwon image: the SVG and GIF decoders are optional and their libraries are not bundled.
-dontwarn com.caverock.androidsvg.**
-dontwarn pl.droidsonroids.gif.**
