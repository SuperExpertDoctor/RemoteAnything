import { UIAbility } from '@kit.AbilityKit'
import { window } from '@kit.ArkUI'
import { hilog } from '@kit.PerformanceAnalysisKit'
import { BusinessError } from '@kit.BasicServicesKit'

export default class EntryAbility extends UIAbility {
  onWindowStageCreate(stage: window.WindowStage): void {
    this.openHome(stage)
  }

  private async openHome(stage: window.WindowStage): Promise<void> {
    try {
      await stage.loadContent('pages/Index')
    } catch (error) {
      // Do not include profile data or SSH parameters in device logs.
      hilog.error(0x0000, 'RemoteAnything', 'Unable to load pages/Index, code=%{public}d',
        (error as BusinessError).code)
    }
  }
}
