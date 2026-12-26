export const call: (id: string, op: string, args: string[]) => Promise<string>;
export const curve: (values: number[], budget: number, smooth: number) => number[];
export const rates: (previous: number[], values: number[]) => number[];
export const idle: (load: number, used: number, limit: number, memory: number) => boolean;
