#if DEBUG && targetEnvironment(simulator)
import Foundation
import WebKit

/// Exercise the bundled page through its controls after the native library has loaded.
/// Only the isolated simulator demo requests this check. No JavaScript from launch arguments.
@MainActor
func verifyEvaluationDemo(in view: WKWebView) {
    let script = """
        const button = (scope, label) => Array.from(document.querySelectorAll(scope + ' button'))
            .find(b => b.textContent.trim() === label);
        const waitUntil = async test => {
            for (let i = 0; i < 240; i++) {
                if (test()) return;
                await new Promise(resolve => setTimeout(resolve, 100));
            }
            throw new Error('Evaluation demo did not render');
        };
        await waitUntil(() => button('.evNav', '模型评估'));
        button('.evNav', '模型评估').click();
        for (const [step, rate] of [['Step 3', '18.00%'], ['Step 7', '21.00%']]) {
            await waitUntil(() => button('.evSummary', step));
            button('.evSummary', step).click();
            await waitUntil(() => document.querySelector('.evSummary .evTile strong')?.textContent === rate);
        }
        return document.querySelectorAll('.evSummary .evPlot').length === 3 &&
            document.documentElement.scrollWidth <= innerWidth + 1;
        """
    view.callAsyncJavaScript(script, arguments: [:], in: nil, in: .page) { result in
        guard case let .success(value) = result, value as? Bool == true else { return }
        let marker = FileManager.default.temporaryDirectory
            .appendingPathComponent("checked-evaluation-\(ProcessInfo.processInfo.processIdentifier)")
        try? Data("ok".utf8).write(to: marker, options: .atomic)
    }
}
#endif
