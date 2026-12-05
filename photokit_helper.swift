// PhotoCleaner Helper: native macOS PhotoKit bridge for:
//   1. Deleting selected assets (macOS presents its own confirmation dialog; moves to Recently Deleted)
//   2. Creating folders/albums and idempotently adding assets (non-destructive)
//
// Launched by app.py via:
//   open -W -n bin/PhotoCleanerHelper.app --args <request.json> <result.json>
//
// Supported request.json formats:
//   1. ["uuid", ...]                                   (legacy delete)
//   2. {"action":"delete","uuids":[...]}               (delete)
//   3. {"action":"apply_albums","root_folder":"...",   (create folders/albums & add assets)
//       "folders":[{"name":"...","albums":[{"name":"...","uuids":[...]}]}]}
import AppKit
import Photos

let args = CommandLine.arguments
let reqPath = args.count > 1 ? args[1] : ""
let outPath = args.count > 2 ? args[2] : ""

func finish(_ d: [String: Any]) -> Never {
    let data = try! JSONSerialization.data(withJSONObject: d)
    if !outPath.isEmpty { try? data.write(to: URL(fileURLWithPath: outPath)) }
    print(String(data: data, encoding: .utf8)!)
    exit((d["ok"] as? Bool) == true ? 0 : 1)
}

func doDelete(_ uuids: [String]) {
    if uuids.isEmpty { finish(["ok": false, "error": "no uuids"]) }
    let ids = uuids.map { $0.contains("/") ? $0 : "\($0)/L0/001" }
    let assets = PHAsset.fetchAssets(withLocalIdentifiers: ids, options: nil)
    if assets.count == 0 { finish(["ok": false, "error": "no matching assets"]) }
    var found: [String] = []
    assets.enumerateObjects { a, _, _ in found.append(String(a.localIdentifier.split(separator: "/")[0])) }
    DispatchQueue.main.async { NSApp.activate(ignoringOtherApps: true) }
    PHPhotoLibrary.shared().performChanges({
        PHAssetChangeRequest.deleteAssets(assets)
    }) { ok, err in
        if ok { finish(["ok": true, "requested": uuids.count, "deleted": found]) }
        finish(["ok": false, "error": err?.localizedDescription ?? "cancelled"])
    }
}

func findChildFolder(named title: String, in parent: PHCollectionList?) -> PHCollectionList? {
    let fetched: PHFetchResult<PHCollection> = parent != nil
        ? PHCollection.fetchCollections(in: parent!, options: nil)
        : PHCollectionList.fetchTopLevelUserCollections(with: nil)
    var hit: PHCollectionList? = nil
    fetched.enumerateObjects { col, _, stop in
        if let list = col as? PHCollectionList, list.localizedTitle == title {
            hit = list
            stop.pointee = true
        }
    }
    return hit
}

func ensureFolder(named title: String, in parent: PHCollectionList?) throws -> (PHCollectionList, Bool) {
    if let existing = findChildFolder(named: title, in: parent) {
        return (existing, false)
    }
    var newId: String? = nil
    try PHPhotoLibrary.shared().performChangesAndWait {
        let req = PHCollectionListChangeRequest.creationRequestForCollectionList(withTitle: title)
        let ph = req.placeholderForCreatedCollectionList
        newId = ph.localIdentifier
        if let p = parent {
            PHCollectionListChangeRequest(for: p)?.addChildCollections([ph] as NSArray)
        }
    }
    guard let id = newId,
          let created = PHCollectionList.fetchCollectionLists(withLocalIdentifiers: [id], options: nil).firstObject else {
        throw NSError(domain: "PhotoCleaner", code: 1, userInfo: [NSLocalizedDescriptionKey: "Failed to fetch created folder \(title)"])
    }
    return (created, true)
}

func findChildAlbum(named title: String, in parent: PHCollectionList?) -> PHAssetCollection? {
    let fetched: PHFetchResult<PHCollection> = parent != nil
        ? PHCollection.fetchCollections(in: parent!, options: nil)
        : PHCollectionList.fetchTopLevelUserCollections(with: nil)
    var hit: PHAssetCollection? = nil
    fetched.enumerateObjects { col, _, stop in
        if let alb = col as? PHAssetCollection, alb.localizedTitle == title {
            hit = alb
            stop.pointee = true
        }
    }
    return hit
}

func ensureAlbum(named title: String, in parent: PHCollectionList?) throws -> (PHAssetCollection, Bool) {
    if let existing = findChildAlbum(named: title, in: parent) {
        return (existing, false)
    }
    var newId: String? = nil
    try PHPhotoLibrary.shared().performChangesAndWait {
        let req = PHAssetCollectionChangeRequest.creationRequestForAssetCollection(withTitle: title)
        let ph = req.placeholderForCreatedAssetCollection
        newId = ph.localIdentifier
        if let p = parent {
            PHCollectionListChangeRequest(for: p)?.addChildCollections([ph] as NSArray)
        }
    }
    guard let id = newId,
          let created = PHAssetCollection.fetchAssetCollections(withLocalIdentifiers: [id], options: nil).firstObject else {
        throw NSError(domain: "PhotoCleaner", code: 2, userInfo: [NSLocalizedDescriptionKey: "Failed to fetch created album \(title)"])
    }
    return (created, true)
}

func doApplyAlbums(_ obj: [String: Any]) {
    do {
        let rootName = (obj["root_folder"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        var rootFolder: PHCollectionList? = nil
        var foldersCreated = 0
        var albumsCreated = 0
        var totalAdded = 0
        var report: [[String: Any]] = []

        if !rootName.isEmpty {
            let (rf, created) = try ensureFolder(named: rootName, in: nil)
            rootFolder = rf
            if created { foldersCreated += 1 }
        }

        let folders = obj["folders"] as? [[String: Any]] ?? []
        for f in folders {
            let fname = (f["name"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            let albums = f["albums"] as? [[String: Any]] ?? []
            if albums.isEmpty { continue }
            var parent: PHCollectionList? = rootFolder
            if !fname.isEmpty {
                let (fl, created) = try ensureFolder(named: fname, in: rootFolder)
                parent = fl
                if created { foldersCreated += 1 }
            }
            for a in albums {
                let aname = (a["name"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
                let uuids = a["uuids"] as? [String] ?? []
                if aname.isEmpty || uuids.isEmpty { continue }
                let (alb, aCreated) = try ensureAlbum(named: aname, in: parent)
                if aCreated { albumsCreated += 1 }

                var existingIds = Set<String>()
                PHAsset.fetchAssets(in: alb, options: nil).enumerateObjects { asset, _, _ in
                    existingIds.insert(asset.localIdentifier)
                }

                let targetIds = uuids.map { $0.contains("/") ? $0 : "\($0)/L0/001" }
                let fetched = PHAsset.fetchAssets(withLocalIdentifiers: targetIds, options: nil)
                var toAdd: [PHAsset] = []
                fetched.enumerateObjects { asset, _, _ in
                    if !existingIds.contains(asset.localIdentifier) {
                        toAdd.append(asset)
                    }
                }
                if !toAdd.isEmpty {
                    try PHPhotoLibrary.shared().performChangesAndWait {
                        PHAssetCollectionChangeRequest(for: alb)?.addAssets(toAdd as NSArray)
                    }
                }
                totalAdded += toAdd.count
                report.append([
                    "folder": fname,
                    "album": aname,
                    "created": aCreated,
                    "requested": uuids.count,
                    "found": fetched.count,
                    "added": toAdd.count,
                    "already_in_album": fetched.count - toAdd.count,
                ])
            }
        }
        finish([
            "ok": true,
            "root_folder": rootName,
            "folders_created": foldersCreated,
            "albums_created": albumsCreated,
            "assets_added": totalAdded,
            "albums": report,
        ])
    } catch {
        finish(["ok": false, "error": error.localizedDescription])
    }
}

func run() {
    guard let data = try? Data(contentsOf: URL(fileURLWithPath: reqPath)),
          let parsed = try? JSONSerialization.jsonObject(with: data) else {
        finish(["ok": false, "error": "bad request file"])
    }
    if let uuids = parsed as? [String] {
        doDelete(uuids)
        return
    }
    if let obj = parsed as? [String: Any] {
        let action = (obj["action"] as? String) ?? "delete"
        if action == "delete" {
            doDelete(obj["uuids"] as? [String] ?? [])
            return
        }
        if action == "apply_albums" {
            doApplyAlbums(obj)
            return
        }
        finish(["ok": false, "error": "unknown action: \(action)"])
    }
    finish(["ok": false, "error": "unsupported request payload"])
}

let app = NSApplication.shared
app.setActivationPolicy(.accessory)
PHPhotoLibrary.requestAuthorization(for: .readWrite) { status in
    DispatchQueue.global(qos: .userInitiated).async {
        guard status == .authorized else {
            finish(["ok": false, "error": "Photos access not granted (status \(status.rawValue)): open System Settings -> Privacy & Security -> Photos -> grant Full Access to PhotoCleaner Helper."])
        }
        run()
    }
}
app.run()
