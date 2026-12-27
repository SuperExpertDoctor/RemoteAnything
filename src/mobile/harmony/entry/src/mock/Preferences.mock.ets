// DevEco Previewer has no device profile store. Never read or persist user data.
class PreviewStore {
  getSync(key: string, fallback: string | boolean): string | boolean {
    return fallback
  }
  putSync(key: string, value: string | boolean): void {}
  async flush(): Promise<void> {}
}

export default class PreviewPreferences {
  static getPreferencesSync(): PreviewStore {
    return new PreviewStore()
  }
}
