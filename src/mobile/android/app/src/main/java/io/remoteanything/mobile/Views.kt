package io.remoteanything.mobile

import android.app.Activity
import android.app.AlertDialog
import android.content.Context
import android.graphics.*
import android.graphics.drawable.GradientDrawable
import android.text.InputType
import android.view.*
import android.widget.*
import java.util.Locale
import kotlin.math.abs

const val INK = 0xff14223e.toInt()
const val SUB = 0xff586780.toInt()
const val BLUE = 0xff315ae7.toInt()
const val TEAL = 0xff008c79.toInt()
const val RED = 0xffb0334e.toInt()
const val LIGHT = 0xffedf2ff.toInt()
const val BG = 0xfff3f6fc.toInt()
const val WHITE = Color.WHITE
val palette = intArrayOf(BLUE,TEAL,0xff8a5ce0.toInt(),0xffc97024.toInt(),RED)
fun fmt(n: Double) = String.format(Locale.US,"%.4g",n).replace(Regex("(\\.\\d*?)0+$"),"$1").trimEnd('.')
fun percent(n: Double) = if(n<0) "—" else n.toInt().toString()+"%"
fun size(n: Double): String {
    if(n<0) return "—"
    var i=0
    var value=n
    while (value>=1024 && i<4) { value/=1024; i++ }
    return fmt(value)+" "+listOf("B","KiB","MiB","GiB","TiB")[i]
}
fun stamp(time: Long) = java.text.SimpleDateFormat("HH:mm:ss",Locale.CHINA).format(java.util.Date(time))
fun Context.dp(v: Int) = (v*resources.displayMetrics.density).toInt()
fun Context.rounded(fill: Int, radius: Int = 14) = GradientDrawable().apply {
    cornerRadius = dp(radius).toFloat()
    setColor(fill)
}

enum class HeaderIcon { BACK, DOWN, RIGHT, PIP }

fun Context.headerIcon(icon: HeaderIcon): android.graphics.drawable.ShapeDrawable {
    val path=Path()
    val edge=when(icon) {
        HeaderIcon.BACK -> {
            path.moveTo(15f,5f); path.lineTo(8f,12f); path.lineTo(15f,19f)
            24
        }
        HeaderIcon.RIGHT -> {
            path.moveTo(9f,5f); path.lineTo(16f,12f); path.lineTo(9f,19f)
            16
        }
        HeaderIcon.DOWN -> {
            path.moveTo(5f,9f); path.lineTo(12f,16f); path.lineTo(19f,9f)
            16
        }
        HeaderIcon.PIP -> {
            path.addRoundRect(2f,4f,22f,20f,3f,3f,Path.Direction.CW)
            path.addRoundRect(12f,11f,19f,17f,1f,1f,Path.Direction.CW)
            20
        }
    }
    return android.graphics.drawable.ShapeDrawable(android.graphics.drawable.shapes.PathShape(path,24f,24f)).apply {
        paint.color=when(icon) { HeaderIcon.PIP -> BLUE; HeaderIcon.BACK -> INK; else -> SUB }
        paint.style=Paint.Style.STROKE
        paint.strokeWidth=if(edge==16) 2.6f else 2f
        paint.strokeJoin=Paint.Join.ROUND
        paint.strokeCap=Paint.Cap.ROUND
        setBounds(0,0,dp(edge),dp(edge))
    }
}

open class Views : Activity() {
    fun stack(horizontal: Boolean = false) = LinearLayout(this).apply {
        orientation = if(horizontal) LinearLayout.HORIZONTAL else LinearLayout.VERTICAL
        if(horizontal) gravity = Gravity.CENTER_VERTICAL
    }
    fun LinearLayout.attach(v: View, weight: Float = 0f, h: Int = -2, margin: Int = 0) {
        val row = orientation==LinearLayout.HORIZONTAL
        val lp = LinearLayout.LayoutParams(if(row) (if(weight>0) 0 else -2) else -1, if(h>0) dp(h) else h, weight)
        val m = dp(margin)
        lp.setMargins(m,m,m,m)
        addView(v,lp)
    }
    fun LinearLayout.row(block: LinearLayout.()->Unit) = attach(stack(true).apply(block))
    fun LinearLayout.card(hero: Boolean=false, block: LinearLayout.()->Unit): LinearLayout {
        val v = stack()
        val d=dp(15)
        v.setPadding(d,d,d,d)
        v.background = if(hero) GradientDrawable(GradientDrawable.Orientation.TL_BR,
            intArrayOf(0xff143ebf.toInt(),0xff5379fc.toInt())).apply { cornerRadius=dp(18).toFloat() }
        else rounded(WHITE,17).apply { setStroke(dp(1),0xffe5ebf6.toInt()) }
        v.block()
        attach(v,margin=5)
        return v
    }
    fun LinearLayout.label(s: String, sp: Int=14, color: Int=INK, bold: Boolean=false, weight: Float=0f): TextView {
        val t=TextView(context)
        t.text=s
        t.textSize=sp.toFloat()
        t.setTextColor(color)
        if (bold) t.setTypeface(Typeface.DEFAULT,Typeface.BOLD)
        t.setPadding(dp(3),dp(5),dp(3),dp(5))
        attach(t,weight)
        return t
    }
    fun LinearLayout.button(s: String, selected: Boolean = false, weight: Float = 0f, action: ()->Unit): TextView {
        val t=TextView(context)
        t.text=s
        t.gravity=Gravity.CENTER
        t.textSize=13f
        t.setTypeface(Typeface.DEFAULT,Typeface.BOLD)
        t.setTextColor(if(selected) WHITE else BLUE)
        t.setPadding(dp(9),dp(6),dp(9),dp(6))
        t.minHeight=dp(44)
        t.background=rounded(if(selected) BLUE else LIGHT,11)
        t.isFocusable=true
        t.setOnClickListener { action() }
        attach(t,weight,margin=3)
        return t
    }
    fun LinearLayout.field(title: String, value: String="", pass: Boolean=false, weight: Float=0f): EditText {
        val t=EditText(context)
        t.hint=title
        t.setText(value)
        t.textSize=15f
        t.setTextColor(INK)
        t.setHintTextColor(SUB)
        t.setSingleLine()
        t.inputType = InputType.TYPE_CLASS_TEXT or (if(pass) InputType.TYPE_TEXT_VARIATION_PASSWORD
            else InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS)
        t.background=rounded(BG,10)
        t.setPadding(dp(13),dp(10),dp(13),dp(10))
        t.isSaveEnabled=false
        t.importantForAutofill=View.IMPORTANT_FOR_AUTOFILL_NO
        attach(t,weight,margin=4)
        return t
    }
    fun LinearLayout.meter(amount: Double, color: Int=BLUE) {
        attach(ProgressBar(context,null,android.R.attr.progressBarStyleHorizontal).apply {
            progressTintList = android.content.res.ColorStateList.valueOf(color)
            progress = (100*amount).toInt().coerceIn(0,100)
        },h=10)
    }
    fun LinearLayout.strip(block: LinearLayout.()->Unit) {
        attach(HorizontalScrollView(context).apply {
            isHorizontalScrollBarEnabled=false
            addView(stack(true).apply(block))
        })
    }
    fun dialog(title: String, form: LinearLayout, ok: String, action: ()->Boolean): AlertDialog {
        val scroll = ScrollView(this)
        scroll.setPadding(dp(14),dp(8),dp(14),dp(8))
        scroll.addView(form)
        val d=AlertDialog.Builder(this).setTitle(title).setView(scroll)
            .setNegativeButton("取消",null).setPositiveButton(ok,null).show()
        d.window?.setBackgroundDrawable(rounded(WHITE,22))
        d.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener { if(action()) d.dismiss() }
        return d
    }
    fun toast(text: String) = Toast.makeText(this,text,Toast.LENGTH_LONG).show()
}

class Plot(context: Context, series: List<DoubleArray>, smooth: Double = 0.0,
           val mini: Boolean=false, private val colors: IntArray=palette, private val zeroFloor: Boolean=false,
           supply: () -> List<DoubleArray> = { series }): View(context) {
    // Off-screen cards allocate no sample arrays and perform no JNI resampling.
    private val raw by lazy(LazyThreadSafetyMode.NONE) { supply().filter { it.size>=2 } }
    private val data by lazy(LazyThreadSafetyMode.NONE) {
        raw.map { Core.curve(it,if(mini)100 else 500,smooth) }
    }
    private val paint=Paint(Paint.ANTI_ALIAS_FLAG)
    private var cursor: Float?=null
    private var zoom=1f
    private val pinch=ScaleGestureDetector(context,object: ScaleGestureDetector.SimpleOnScaleGestureListener(){
        override fun onScale(detector: ScaleGestureDetector): Boolean {
            zoom=(zoom*detector.scaleFactor).coerceIn(1f,16f)
            cursor=null
            invalidate()
            return true
        }
    })
    override fun onTouchEvent(event: MotionEvent): Boolean {
        if(mini) return false
        pinch.onTouchEvent(event)
        if(event.pointerCount>1 || event.actionMasked==MotionEvent.ACTION_MOVE) parent.requestDisallowInterceptTouchEvent(true)
        if(!pinch.isInProgress && event.pointerCount==1) cursor=event.x
        if(event.actionMasked==MotionEvent.ACTION_UP) performClick()
        invalidate()
        return true
    }
    override fun performClick(): Boolean { super.performClick(); return true }
    override fun onDraw(c: Canvas) {
        if(data.isEmpty()) return
        val scale=resources.displayMetrics.density
        val left=if(mini) 0f else 47f*scale
        val right=width-6*scale
        val top=if(mini) 3f*scale else 24f*scale
        val bottom=height-(if(mini) 4 else 20)*scale
        if(right<=left || bottom<=top) return
        val xmax=data.maxOf { it[it.size-2] }
        val xmin=xmax-(xmax-data.minOf { it[0] }).coerceAtLeast(1.0)/zoom
        var ymin=Double.POSITIVE_INFINITY
        var ymax=Double.NEGATIVE_INFINITY
        for(line in data) for(i in line.indices step 2) if(line[i]>=xmin){
            ymin=minOf(ymin,line[i+1]); ymax=maxOf(ymax,line[i+1])
        }
        if(ymin==ymax) { ymin-=.5; ymax+=.5 }
        if(zeroFloor && ymin<0) ymin=0.0
        fun x(t: Double)=left+((t-xmin)/(xmax-xmin)).toFloat()*(right-left)
        fun y(v: Double)=bottom-((v-ymin)/(ymax-ymin)).toFloat()*(bottom-top)
        paint.textSize=10*scale
        if(!mini) {
            paint.style=Paint.Style.FILL
            paint.color=SUB
            for(i in 0..2) {
                if(i==1 && height<150*scale) continue
                val label=fmt(ymax-(ymax-ymin)*i/2)
                paint.textScaleX=minOf(1f,(left-4*scale)/paint.measureText(label))
                c.drawText(label,0f,top+(bottom-top)*i/2,paint)
                paint.textScaleX=1f
            }
            c.drawText(xmin.toLong().toString(),left,height-3*scale,paint)
            val end=xmax.toLong().toString()
            c.drawText(end,right-paint.measureText(end),height-3*scale,paint)
            paint.color=0xffe1e7f3.toInt()
            paint.strokeWidth=1f
            for(i in 0..4) c.drawLine(left,top+(bottom-top)*i/4,right,top+(bottom-top)*i/4,paint)
        }
        c.save()
        c.clipRect(left-1,top-4,right+5,bottom+4)
        data.forEachIndexed { j,line ->
            val path=Path()
            for(i in line.indices step 2) {
                if(i==0) path.moveTo(x(line[i]),y(line[i+1])) else path.lineTo(x(line[i]),y(line[i+1]))
            }
            paint.color=if(mini) 0xff65e4d5.toInt() else colors[j%colors.size]
            paint.style=Paint.Style.STROKE
            paint.strokeWidth=1.8f*scale
            paint.strokeJoin=Paint.Join.ROUND
            c.drawPath(path,paint)
            val end=x(line[line.size-2])
            paint.style=Paint.Style.FILL
            c.drawCircle(end,y(line.last()),2.5f*scale,paint)
            if(j==0 && !mini) {
                path.lineTo(end,bottom); path.lineTo(x(line[0]),bottom); path.close()
                val rgb=paint.color and 0x00ffffff
                paint.shader=LinearGradient(0f,top,0f,bottom,0x33000000 or rgb,0x03000000 or rgb,Shader.TileMode.CLAMP)
                c.drawPath(path,paint)
                paint.shader=null
            }
        }
        c.restore()
        cursor?.let { px ->
            val tx=px.coerceIn(left,right)
            val t=xmin+(tx-left)/(right-left)*(xmax-xmin)
            paint.color=SUB
            paint.strokeWidth=scale
            c.drawLine(tx,top,tx,bottom,paint)
            val values=raw.take(3).map { line ->
                val i=(line.indices step 2).minByOrNull { abs(t-line[it]) } ?: 0
                line[i].toLong().toString()+" · "+fmt(line[i+1])
            }
            c.drawText(values.joinToString("    "),0f,13*scale,paint)
        }
    }
}
