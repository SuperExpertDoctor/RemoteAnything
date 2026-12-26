package io.remoteanything.mobile

import java.util.concurrent.locks.ReentrantLock
import kotlin.concurrent.withLock

// One reader per open shell. When the UI falls behind, pause reads instead
// of dropping shell output or scheduling another runnable for every packet.
class TerminalBuffer(private val capacity: Int = 32768) {
    private val lock = ReentrantLock()
    private val room = lock.newCondition()
    private val pending = StringBuilder()
    private var closed = false

    fun write(text: String, schedule: () -> Unit): Boolean {
        var index = 0
        while(index<text.length) {
            val first = lock.withLock {
                while(!closed && pending.length==capacity) room.await()
                if(closed) return false
                val empty = pending.isEmpty()
                val end = minOf(text.length,index+capacity-pending.length)
                pending.append(text,index,end)
                index = end
                empty
            }
            if(first) schedule()
        }
        return true
    }

    fun drain(): String = lock.withLock {
        val text = pending.toString()
        pending.setLength(0)
        room.signalAll()
        text
    }

    fun close() = lock.withLock {
        closed = true
        pending.setLength(0)
        room.signalAll()
    }
}
