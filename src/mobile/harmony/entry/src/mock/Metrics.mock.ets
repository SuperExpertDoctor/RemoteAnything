// The Windows layout preview cannot load a HarmonyOS ELF library.
// Do not pretend that a host was contacted or accept a connection in preview.
export async function call(id: string, op: string, args: string[]): Promise<string> {
  throw new Error('DevEco 预览器仅用于检查界面。请在模拟器或真机上调试 SSH。')
}
export function curve(values: number[], budget: number, smooth: number): number[] {
  return values.slice(0, budget * 2)
}
export function rates(previous: number[], values: number[]): number[] {
  return []
}
export function idle(load: number, used: number, limit: number, memory: number): boolean {
  return load <= limit && used <= memory
}
