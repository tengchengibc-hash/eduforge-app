package com.eduforge.app

import android.content.Intent
import android.media.AudioAttributes
import android.os.Bundle
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import android.webkit.JavascriptInterface
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.activity.OnBackPressedCallback
import androidx.appcompat.app.AppCompatActivity
import androidx.webkit.WebViewAssetLoader
import java.util.Locale
import java.util.UUID

class MainActivity : AppCompatActivity(), TextToSpeech.OnInitListener {

    private lateinit var webView: WebView
    private var tts: TextToSpeech? = null
    @Volatile
    private var isTtsReady = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        webView = WebView(this)
        setContentView(webView)

        tts = TextToSpeech(this, this)

        val settings: WebSettings = webView.settings
        settings.javaScriptEnabled = true
        settings.domStorageEnabled = true
        settings.databaseEnabled = true
        settings.mediaPlaybackRequiresUserGesture = false
        settings.mixedContentMode = WebSettings.MIXED_CONTENT_COMPATIBILITY_MODE
        settings.allowFileAccess = false

        val assetLoader = WebViewAssetLoader.Builder()
            .addPathHandler("/assets/", WebViewAssetLoader.AssetsPathHandler(this))
            .build()

        webView.webChromeClient = WebChromeClient()
        webView.webViewClient = object : WebViewClient() {
            override fun shouldInterceptRequest(
                view: WebView,
                request: WebResourceRequest
            ): WebResourceResponse? {
                val url = request.url
                // 仅对 appassets.androidplatform.net 本地托管路径进行资源拦截，外网 HTTPS 语音请求正常放行
                if (url.host == "appassets.androidplatform.net") {
                    return assetLoader.shouldInterceptRequest(url)
                }
                return null
            }
        }

        webView.addJavascriptInterface(AndroidTtsBridge(), "AndroidTTS")
        webView.loadUrl("https://appassets.androidplatform.net/assets/www/index.html")

        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                if (webView.canGoBack()) {
                    webView.goBack()
                } else {
                    isEnabled = false
                    onBackPressedDispatcher.onBackPressed()
                }
            }
        })
    }

    override fun onInit(status: Int) {
        if (status == TextToSpeech.SUCCESS) {
            isTtsReady = true
            try {
                tts?.setAudioAttributes(
                    AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_MEDIA)
                        .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                        .build()
                )
            } catch (_: Throwable) {
            }
            tts?.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
                override fun onStart(utteranceId: String?) {}
                override fun onDone(utteranceId: String?) {
                    notifyJsDone()
                }
                @Deprecated("Deprecated in Java")
                override fun onError(utteranceId: String?) {
                    notifyJsDone()
                }
                override fun onError(utteranceId: String?, errorCode: Int) {
                    notifyJsDone()
                }
            })
        } else {
            isTtsReady = false
        }
    }

    private fun resolveLocale(lang: String): Locale {
        return when {
            lang.equals("en-GB", ignoreCase = true) -> Locale.UK
            lang.startsWith("en", ignoreCase = true) -> Locale.US
            else -> Locale.CHINA
        }
    }

    private fun notifyJsDone() {
        webView.post {
            webView.evaluateJavascript(
                "if (window.__onAndroidTtsDone) { var cb = window.__onAndroidTtsDone; window.__onAndroidTtsDone = null; cb(); }",
                null
            )
        }
    }

    inner class AndroidTtsBridge {
        @JavascriptInterface
        fun isAvailable(lang: String): Boolean {
            if (!isTtsReady || tts == null) return false
            val target = resolveLocale(lang)
            val res = tts?.isLanguageAvailable(target) ?: TextToSpeech.LANG_NOT_SUPPORTED
            if (res >= TextToSpeech.LANG_AVAILABLE) return true
            if (target == Locale.UK) {
                val usRes = tts?.isLanguageAvailable(Locale.US) ?: TextToSpeech.LANG_NOT_SUPPORTED
                return usRes >= TextToSpeech.LANG_AVAILABLE
            }
            return false
        }

        @JavascriptInterface
        fun speak(text: String, lang: String, rate: Float): Boolean {
            if (!isTtsReady || tts == null || text.isBlank()) {
                return false
            }
            val target = resolveLocale(lang)
            var langStatus = tts?.isLanguageAvailable(target) ?: TextToSpeech.LANG_NOT_SUPPORTED
            var effectiveLocale = target
            if (langStatus < TextToSpeech.LANG_AVAILABLE && target == Locale.UK) {
                langStatus = tts?.isLanguageAvailable(Locale.US) ?: TextToSpeech.LANG_NOT_SUPPORTED
                effectiveLocale = Locale.US
            }
            if (langStatus < TextToSpeech.LANG_AVAILABLE) {
                return false
            }
            runOnUiThread {
                try {
                    tts?.language = effectiveLocale
                    tts?.setSpeechRate(rate.coerceIn(0.5f, 2.0f))
                    val uid = UUID.randomUUID().toString()
                    val params = Bundle()
                    val rc = tts?.speak(text, TextToSpeech.QUEUE_FLUSH, params, uid)
                    if (rc != TextToSpeech.SUCCESS) {
                        notifyJsDone()
                    }
                } catch (_: Throwable) {
                    notifyJsDone()
                }
            }
            return true
        }

        @JavascriptInterface
        fun stop() {
            runOnUiThread {
                try {
                    tts?.stop()
                } catch (_: Throwable) {
                }
            }
        }

        @JavascriptInterface
        fun shareText(filename: String, content: String) {
            runOnUiThread {
                val intent = Intent(Intent.ACTION_SEND).apply {
                    type = "text/plain"
                    putExtra(Intent.EXTRA_SUBJECT, filename)
                    putExtra(Intent.EXTRA_TEXT, content)
                }
                startActivity(Intent.createChooser(intent, "分享学习报告：$filename"))
            }
        }
    }

    override fun onDestroy() {
        tts?.stop()
        tts?.shutdown()
        super.onDestroy()
    }
}
