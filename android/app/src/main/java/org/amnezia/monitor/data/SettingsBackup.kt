package org.amnezia.monitor.data

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import java.security.SecureRandom
import java.util.Base64
import javax.crypto.Cipher
import javax.crypto.SecretKeyFactory
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.PBEKeySpec
import javax.crypto.spec.SecretKeySpec

/** Тот же формат, что settings_backup.py: PBKDF2-HMAC-SHA256 и AES-256-GCM. Пароль не пишется в журнал. */
object SettingsBackup {
    const val ITERS = 200_000
    private const val MIN_PASS = 8
    private val json = Json { ignoreUnknownKeys = true }

    class BackupException(message: String) : Exception(message)

    fun seal(payload: String, passphrase: String): String {
        if (passphrase.length < MIN_PASS) throw BackupException("парольная фраза короче 8 символов")
        val salt = ByteArray(16).also { SecureRandom().nextBytes(it) }
        val nonce = ByteArray(12).also { SecureRandom().nextBytes(it) }
        return sealWith(payload, passphrase, salt, nonce)
    }

    fun sealWith(payload: String, passphrase: String, salt: ByteArray, nonce: ByteArray): String {
        if (passphrase.length < MIN_PASS) throw BackupException("парольная фраза короче 8 символов")
        val ct = crypt(Cipher.ENCRYPT_MODE, passphrase, salt, nonce, payload.toByteArray(Charsets.UTF_8))
        return "{\"v\":1,\"kdf\":\"pbkdf2-sha256\",\"iter\":$ITERS," +
            "\"salt\":\"${b64(salt)}\",\"nonce\":\"${b64(nonce)}\",\"ct\":\"${b64(ct)}\"}"
    }

    fun open(text: String, passphrase: String): String {
        val doc = try {
            json.parseToJsonElement(text).jsonObject
        } catch (_: Exception) {
            throw BackupException("файл резервной копии повреждён")
        }
        val iter = doc["iter"]?.jsonPrimitive?.intOrNull
        val kdf = doc["kdf"]?.jsonPrimitive?.content
        val ver = doc["v"]?.jsonPrimitive?.intOrNull
        if (ver != 1 || kdf != "pbkdf2-sha256" || iter != ITERS) {
            throw BackupException("это не файл Amnezia Monitor")
        }
        return try {
            val plain = crypt(
                Cipher.DECRYPT_MODE,
                passphrase,
                unb64(doc.getValue("salt").jsonPrimitive.content),
                unb64(doc.getValue("nonce").jsonPrimitive.content),
                unb64(doc.getValue("ct").jsonPrimitive.content),
            )
            String(plain, Charsets.UTF_8)
        } catch (e: BackupException) {
            throw e
        } catch (_: Exception) {
            throw BackupException("неверная парольная фраза или файл повреждён")
        }
    }

    private fun crypt(mode: Int, passphrase: String, salt: ByteArray, nonce: ByteArray, data: ByteArray): ByteArray {
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(mode, key(passphrase, salt), GCMParameterSpec(128, nonce))
        return cipher.doFinal(data)
    }

    private fun key(passphrase: String, salt: ByteArray): SecretKeySpec {
        val spec = PBEKeySpec(passphrase.toCharArray(), salt, ITERS, 256)
        val raw = SecretKeyFactory.getInstance("PBKDF2WithHmacSHA256").generateSecret(spec).encoded
        return SecretKeySpec(raw, "AES")
    }

    private fun b64(raw: ByteArray): String = Base64.getEncoder().encodeToString(raw)

    private fun unb64(text: String): ByteArray = Base64.getDecoder().decode(text)
}
