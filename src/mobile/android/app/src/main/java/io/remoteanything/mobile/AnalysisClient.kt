package io.remoteanything.mobile

import org.json.JSONObject
import java.net.URI
import javax.net.ssl.HttpsURLConnection
import java.io.ByteArrayOutputStream
import java.util.concurrent.atomic.AtomicReference

/** Local HTTPS only. This never goes through the remote SSH command runner. */
internal class AnalysisClient {
    private val request = AtomicReference<HttpsURLConnection?>()
    fun cancel() { request.getAndSet(null)?.disconnect() }

    fun query(input: JSONObject): String {
        val endpoint = URI(input.getString("url"))
        val listing = endpoint.path?.endsWith("/models") == true
        require(endpoint.scheme == "https" && endpoint.host != null && endpoint.userInfo == null &&
                endpoint.query == null && endpoint.fragment == null && (listing || endpoint.path.endsWith("/chat/completions")))
        val secret = input.getString("key")
        val body = input.getString("body").toByteArray(Charsets.UTF_8)
        require(body.size <= 16_384 && secret.matches(Regex("[!-~]{1,1024}")))
        val connection = endpoint.toURL().openConnection() as HttpsURLConnection
        request.set(connection)
        try {
            connection.apply {
                instanceFollowRedirects = false
                connectTimeout = 8000
                readTimeout = 35000
                useCaches = false
                requestMethod = if (listing) "GET" else "POST"
                if (!listing) {
                    doOutput = true
                    setFixedLengthStreamingMode(body.size)
                }
                setRequestProperty("Content-Type", "application/json")
                setRequestProperty("Authorization", "Bearer "+secret)
            }
            if (!listing) connection.outputStream.use { it.write(body) }
            val status = connection.responseCode
            val reply = JSONObject().put("status",status)
            if (status == 200) {
                val bytes = ByteArrayOutputStream()
                connection.inputStream.use {
                    val buf = ByteArray(4096)
                    while(true) {
                        val read = it.read(buf)
                        if(read < 0)break
                        require(bytes.size()+read <= 131072 && request.get() === connection)
                        bytes.write(buf,0,read)
                    }
                }
                val response = JSONObject(bytes.toString("UTF-8"))
                if (listing) {
                    val models = org.json.JSONArray()
                    val data = response.optJSONArray("data")
                    if (data != null) for (i in 0 until minOf(data.length(), 128)) {
                        val name = data.optJSONObject(i)?.optString("id").orEmpty()
                        if (name.length in 1..128 && !name.contains(secret)) models.put(name)
                    }
                    return reply.put("models", models).toString()
                }
                val result = response.optJSONArray("choices")?.optJSONObject(0)?.optJSONObject("message")
                    ?.optString("content").orEmpty().take(4096)
                reply.put("text",result.replace(secret,"***"))
            }
            return reply.toString()
        } finally {
            request.compareAndSet(connection,null)
            connection.disconnect()
        }
    }
}