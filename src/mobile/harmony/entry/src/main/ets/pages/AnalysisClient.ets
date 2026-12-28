import { rcp } from '@kit.RemoteCommunicationKit'
import { util } from '@kit.ArkTS'

class AnalysisInput {
  url: string = ''
  key: string = ''
  body: string = ''
}
class Answer {
  content: string = ''
}
class Choice {
  message: Answer = new Answer()
}
class Completion {
  choices: Choice[] = []
}
class AnalysisReply {
  status: number = 0
  text: string = ''
}

export class AnalysisClient {
  private connection: rcp.Session | undefined = undefined
  cancel(): void {
    const session = this.connection
    this.connection = undefined
    if (session) session.close()
  }

  async query(input: string): Promise<string> {
    const params = JSON.parse(input) as AnalysisInput
    if (!/^https:\/\/[a-zA-Z0-9.-]+(:[0-9]{1,5})?(\/[a-zA-Z0-9._~-]+)*\/chat\/completions$/.test(params.url) ||
        !/^[!-~]{1,1024}$/.test(params.key) || params.body.length > 16384) {
      throw new Error('Invalid request')
    }
    // A one-request RCP session can refuse redirects on both API 18 and 23.
    const call = rcp.createSession({
      requestConfiguration: {
        transfer: { autoRedirect: false, timeout: { connectMs: 8000, transferMs: 35000 } }
      },
      headers: { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + params.key }
    })
    this.connection = call
    try {
      const body = new Uint8Array(131072)
      let length = 0
      const result = await call.post(params.url, params.body, (chunk: ArrayBuffer): void => {
        if (this.connection !== call || length + chunk.byteLength > body.length) {
          if (this.connection === call) this.cancel()
          throw new Error('Invalid response')
        }
        body.set(new Uint8Array(chunk), length)
        length += chunk.byteLength
      })
      const answer = new AnalysisReply()
      answer.status = result.statusCode
      if (answer.status === 200) {
        const text = util.TextDecoder.create('utf-8').decodeToString(body.subarray(0, length))
        const response = JSON.parse(text) as Completion
        answer.text = response.choices[0].message.content.slice(0,4096).split(params.key).join('***')
      }
      return JSON.stringify(answer)
    } finally {
      if (this.connection === call) this.cancel()
    }
  }
}
