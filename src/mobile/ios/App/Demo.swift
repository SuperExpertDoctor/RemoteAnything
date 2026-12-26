import Foundation

// Explicit opt-in only. Demo sessions never pass through the native transport.
enum DemoData {
    static let transcript = """
    train@atlas-a ~/GeoOPSD $ pwd
    /data/GeoOPSD

    train@atlas-a ~/GeoOPSD $ ls
    configs/       models/       tf-logs/
    data/          scripts/      weights/
    README.md      train.py      train.log

    train@atlas-a ~/GeoOPSD $ nvidia-smi
    GPU   Util    Memory          Temp
      0    92%     20.8 / 24 GiB   68°C
      1    76%     16.4 / 24 GiB   61°C
      2    99%     23.1 / 24 GiB   72°C
      3     2%      0.4 / 24 GiB   34°C

    train@atlas-a ~/GeoOPSD $ tail -4 train.log
    [19600] loss 0.1384   lr 1.6e-5
    [19800] loss 0.1357   lr 1.5e-5
    [20000] loss 0.1329   lr 1.5e-5
    Saved weights/step_20000.pt

    """
    static func list(_ path: String) -> FolderListing {
        let home = "/data/GeoOPSD"
        let folder = path == "." || path.hasSuffix("/..") ? home : path
        let names = folder == home ? ["configs","data","models","tf-logs","weights","README.md","train.py","train.log"]
            : [folder.hasSuffix("tf-logs") ? "events.out.tfevents.demo" : "example.txt"]
        let items = names.enumerated().map { i,n in
            FolderListing.Entry(name:n,directory:folder == home && i < 5,size:UInt64((i+1)*1024),mtime:0)
        }
        return FolderListing(path:folder,items:items,truncated:false)
    }
    static func inspection(_ tool: Inspection) -> String {
        switch tool {
        case .gpu: return "PID     Process   VRAM\n4491    python    20.8 GiB"
        case .processes: return "PID    CPU     RSS (KiB)  STATE   COMMAND\n4491   36.8    6518200    R       python"
        case .git: return "* 09ee415 (main) Update metrics\n* 352acbd Add dataset"
        case .ports: return "LISTEN   127.0.0.1:6006    tensorboard"
        case .conda: return "base         /opt/conda\nagentopsd  * /opt/conda/envs/agentopsd"
        }
    }
}
