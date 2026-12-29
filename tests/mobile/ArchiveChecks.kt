package io.remoteanything.mobile

import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.nio.file.Files
import java.util.Base64

// JVM test using org.json and a newly-created, disposable app-private directory.
fun main() {
    val root=Files.createTempDirectory("ra-archive-").toFile()
    try {
        val files=ExperimentFiles(root)
        val key="w"+"b".repeat(24)
        val record="r"+"a".repeat(24)
        fun call(action:String,k:String,value:String="")=
            files.call(action,JSONObject().put("key",k).put("value",value))
        check(call("read","index")=="null")
        val snapshot=JSONObject().put("version",1).put("runs",JSONArray()).toString()
        check(call("write",record,snapshot)=="true")
        check(call("read",record)==snapshot)
        check(runCatching{call("write",record,snapshot)}.isFailure)
        check(runCatching{call("read","../index")}.isFailure)
        check(runCatching{call("delete","index")}.isFailure)
        val index=JSONObject().put("version",1).put("revision",1).put("items",JSONArray()).toString()
        check(call("write","index",index)=="true")
        check(runCatching{call("write","index",index)}.isFailure)
        check(call("read","index")==index)
        val bytes=ByteArray(1_048_576+11) { (it%231).toByte() }
        fun write(start:Int,end:Int):Int=files.call("weight",
            JSONObject().put("key",key).put("size",bytes.size).put("offset",start)
                .put("chunk",Base64.getEncoder().encodeToString(bytes.copyOfRange(start,end)))).toInt()
        check(runCatching{write(100,300)}.isFailure)
        check(write(0,1_048_576)==1_048_576)
        check(runCatching{write(0,1_048_576)}.isFailure)
        check(runCatching{write(1_048_576,bytes.lastIndex)}.isFailure)
        check(write(1_048_576,bytes.size)==bytes.size)
        val out=ByteArrayOutputStream()
        files.export(JSONObject().put("key",key).put("size",bytes.size),out)
        check(out.toByteArray().contentEquals(bytes))
        check(JSONArray(files.call("files",JSONObject())).length()==2)
        check(call("delete",key)=="true" && call("delete",record)=="true")
        check(JSONArray(files.call("files",JSONObject())).length()==0)
        println("Archive checks passed")
    } finally {
        root.listFiles()?.forEach { check(it.delete()) }
        check(root.delete())
    }
}
