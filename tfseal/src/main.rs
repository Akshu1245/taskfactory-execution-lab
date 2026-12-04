//! tfseal: tamper-evident seal for TaskFactory outputs.
//!
//!   tfseal keygen <keyfile>                      writes 32-byte secret key + prints public key (hex)
//!   tfseal seal   <dir> <keyfile> [-o out.json]  hashes every file, Merkle root, Ed25519 signs it
//!   tfseal verify <dir> <manifest.json> [--pub HEX]
//!   tfseal chain  <receipts.jsonl>               checks a hash-chained receipt log (prev links)
//!
//! Tamper-EVIDENT, not tamper-proof: whoever holds the files can change them, but any change
//! to any byte, any added or removed file, or a forged root makes `verify` fail.
use ed25519_dalek::{Signature, Signer, SigningKey, Verifier, VerifyingKey};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::{env, fs, process};

const DOMAIN: &[u8] = b"taskfactory-seal-v1";
const MANIFEST: &str = "SEAL.json";

#[derive(Serialize, Deserialize)]
struct Manifest {
    version: u32,
    files: BTreeMap<String, String>, // relative path -> sha256 hex
    root: String,                    // merkle root hex
    public_key: String,
    signature: String,
}

fn sha(data: &[u8]) -> [u8; 32] {
    let d = Sha256::digest(data);
    let mut o = [0u8; 32];
    o.copy_from_slice(d.as_slice());
    o
}

fn hx(b: &[u8]) -> String {
    hex::encode(b)
}

/// Leaf = H(0x00 || path || 0x00 || filehash); node = H(0x01 || left || right).
/// Path is bound into the leaf, so renaming a file changes the root.
fn merkle_root(files: &BTreeMap<String, String>) -> [u8; 32] {
    let mut level: Vec<[u8; 32]> = files
        .iter()
        .map(|(p, h)| {
            let mut v = vec![0u8];
            v.extend_from_slice(p.as_bytes());
            v.push(0);
            v.extend_from_slice(h.as_bytes());
            sha(&v)
        })
        .collect();
    if level.is_empty() {
        return sha(b"empty");
    }
    while level.len() > 1 {
        level = level
            .chunks(2)
            .map(|c| {
                let mut v = vec![1u8];
                v.extend_from_slice(&c[0]);
                v.extend_from_slice(c.get(1).unwrap_or(&c[0]));
                sha(&v)
            })
            .collect();
    }
    level[0]
}

fn hash_dir(dir: &Path) -> BTreeMap<String, String> {
    let mut m = BTreeMap::new();
    for e in walkdir::WalkDir::new(dir).follow_links(false).sort_by_file_name() {
        let e = e.unwrap_or_else(|err| die(&format!("walk error: {err}")));
        if e.file_type().is_symlink() {
            die(&format!("symlink not allowed in sealed tree: {}", e.path().display()));
        }
        if !e.file_type().is_file() {
            continue;
        }
        let rel = e.path().strip_prefix(dir).unwrap().to_string_lossy().replace('\\', "/");
        if rel == MANIFEST {
            continue;
        }
        let data = fs::read(e.path()).unwrap_or_else(|err| die(&format!("read {rel}: {err}")));
        m.insert(rel, hx(&sha(&data)));
    }
    m
}

fn signed_message(root: &[u8; 32]) -> Vec<u8> {
    let mut v = DOMAIN.to_vec();
    v.extend_from_slice(root);
    v
}

fn die(msg: &str) -> ! {
    eprintln!("tfseal: {msg}");
    process::exit(2)
}

fn load_key(path: &Path) -> SigningKey {
    let b = fs::read(path).unwrap_or_else(|e| die(&format!("key: {e}")));
    let arr: [u8; 32] = b.as_slice().try_into().unwrap_or_else(|_| die("key file must be 32 bytes"));
    SigningKey::from_bytes(&arr)
}

fn keygen(path: &Path) {
    if path.exists() {
        die("key file exists; refusing to overwrite");
    }
    let mut seed = [0u8; 32];
    // OS random source on every platform (Linux, macOS, Windows), no /dev/urandom assumption
    getrandom::fill(&mut seed).unwrap_or_else(|e| die(&format!("os random source: {e}")));
    fs::write(path, seed).unwrap();
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(path, fs::Permissions::from_mode(0o600)).unwrap();
    }
    println!("{}", hx(SigningKey::from_bytes(&seed).verifying_key().as_bytes()));
}

fn seal(dir: &Path, key: &Path, out: Option<PathBuf>) {
    let sk = load_key(key);
    let files = hash_dir(dir);
    let root = merkle_root(&files);
    let sig = sk.sign(&signed_message(&root));
    let m = Manifest {
        version: 1,
        root: hx(&root),
        public_key: hx(sk.verifying_key().as_bytes()),
        signature: hx(&sig.to_bytes()),
        files,
    };
    let out = out.unwrap_or_else(|| dir.join(MANIFEST));
    fs::write(&out, serde_json::to_string_pretty(&m).unwrap()).unwrap();
    println!("sealed {} files root={} -> {}", m.files.len(), m.root, out.display());
}

/// Returns list of problems; empty = valid.
fn verify(dir: &Path, manifest: &Path, pinned_pub: Option<&str>) -> Vec<String> {
    let mut problems = vec![];
    let m: Manifest = serde_json::from_slice(&fs::read(manifest).unwrap_or_else(|e| die(&format!("manifest: {e}"))))
        .unwrap_or_else(|e| die(&format!("manifest json: {e}")));
    if let Some(p) = pinned_pub {
        if p != m.public_key {
            problems.push(format!("public key {} is not the pinned key", m.public_key));
        }
    }
    let actual = hash_dir(dir);
    for (p, h) in &m.files {
        match actual.get(p) {
            None => problems.push(format!("missing: {p}")),
            Some(a) if a != h => problems.push(format!("modified: {p}")),
            _ => {}
        }
    }
    for p in actual.keys() {
        if !m.files.contains_key(p) {
            problems.push(format!("added: {p}"));
        }
    }
    let root = merkle_root(&m.files);
    if hx(&root) != m.root {
        problems.push("manifest root does not match its own file list (manifest edited)".into());
    }
    let pk_bytes: [u8; 32] = hex::decode(&m.public_key).ok().and_then(|v| v.try_into().ok())
        .unwrap_or_else(|| die("bad public key"));
    let sig_bytes: [u8; 64] = hex::decode(&m.signature).ok().and_then(|v| v.try_into().ok())
        .unwrap_or_else(|| die("bad signature encoding"));
    let ok = VerifyingKey::from_bytes(&pk_bytes)
        .map(|vk| vk.verify(&signed_message(&root), &Signature::from_bytes(&sig_bytes)).is_ok())
        .unwrap_or(false);
    if !ok {
        problems.push("signature INVALID".into());
    }
    problems
}

/// Each line must carry "prev": sha256 of the previous raw line ("" for the first).
fn chain(path: &Path) -> Vec<String> {
    let text = fs::read_to_string(path).unwrap_or_else(|e| die(&format!("receipts: {e}")));
    let mut prev = String::new();
    let mut problems = vec![];
    for (i, line) in text.lines().enumerate() {
        let v: serde_json::Value = serde_json::from_str(line).unwrap_or_else(|_| die(&format!("line {} not json", i + 1)));
        let got = v.get("prev").and_then(|x| x.as_str()).unwrap_or("<none>");
        if got != prev {
            problems.push(format!("line {}: chain broken (edited, inserted or removed line before it)", i + 1));
        }
        prev = hx(&sha(line.as_bytes()));
    }
    problems
}

fn report(problems: Vec<String>, what: &str) {
    if problems.is_empty() {
        println!("OK: {what} verified");
    } else {
        for p in &problems {
            println!("FAIL: {p}");
        }
        process::exit(1);
    }
}

fn main() {
    let a: Vec<String> = env::args().collect();
    let arg = |i: usize| a.get(i).map(PathBuf::from).unwrap_or_else(|| die("missing argument; see --help"));
    let flag = |name: &str| a.iter().position(|x| x == name).and_then(|i| a.get(i + 1)).cloned();
    match a.get(1).map(String::as_str) {
        Some("keygen") => keygen(&arg(2)),
        Some("seal") => seal(&arg(2), &arg(3), flag("-o").map(PathBuf::from)),
        Some("verify") => report(verify(&arg(2), &arg(3), flag("--pub").as_deref()), "seal"),
        Some("chain") => report(chain(&arg(2)), "receipt chain"),
        _ => {
            println!("tfseal keygen <key> | seal <dir> <key> [-o out] | verify <dir> <manifest> [--pub HEX] | chain <receipts.jsonl>");
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn tmpdir(name: &str) -> PathBuf {
        let d = env::temp_dir().join(format!("tfseal-{name}-{}", process::id()));
        let _ = fs::remove_dir_all(&d);
        fs::create_dir_all(d.join("t1/tests")).unwrap();
        fs::write(d.join("t1/instruction.md"), "fix bug").unwrap();
        fs::write(d.join("t1/tests/f2p.json"), "[\"a\"]").unwrap();
        d
    }

    fn sealed(name: &str) -> (PathBuf, PathBuf) {
        let d = tmpdir(name);
        let key = env::temp_dir().join(format!("tfseal-{name}-{}.key", process::id()));
        fs::write(&key, [7u8; 32]).unwrap();
        seal(&d, &key, None);
        (d, key)
    }

    #[test]
    fn clean_tree_verifies() {
        let (d, _) = sealed("clean");
        assert!(verify(&d, &d.join(MANIFEST), None).is_empty());
    }

    #[test]
    fn one_byte_change_detected() {
        let (d, _) = sealed("byte");
        fs::write(d.join("t1/tests/f2p.json"), "[\"b\"]").unwrap();
        let p = verify(&d, &d.join(MANIFEST), None);
        assert!(p.iter().any(|x| x.contains("modified: t1/tests/f2p.json")), "{p:?}");
    }

    #[test]
    fn added_removed_renamed_detected() {
        let (d, _) = sealed("arr");
        fs::write(d.join("t1/extra.txt"), "x").unwrap();
        fs::rename(d.join("t1/instruction.md"), d.join("t1/INSTRUCTION.md")).unwrap();
        let p = verify(&d, &d.join(MANIFEST), None);
        assert!(p.iter().any(|x| x.starts_with("added: t1/extra.txt")));
        assert!(p.iter().any(|x| x.starts_with("missing: t1/instruction.md")));
    }

    #[test]
    fn forged_manifest_detected() {
        // attacker edits a file AND updates its hash in the manifest: root/signature must fail
        let (d, _) = sealed("forge");
        fs::write(d.join("t1/instruction.md"), "easier").unwrap();
        let mf = d.join(MANIFEST);
        let mut m: Manifest = serde_json::from_slice(&fs::read(&mf).unwrap()).unwrap();
        m.files.insert("t1/instruction.md".into(), hx(&sha(b"easier")));
        fs::write(&mf, serde_json::to_string(&m).unwrap()).unwrap();
        let p = verify(&d, &mf, None);
        assert!(p.iter().any(|x| x.contains("manifest edited")) || p.iter().any(|x| x.contains("INVALID")), "{p:?}");
    }

    #[test]
    fn resigned_with_other_key_caught_by_pin() {
        let (d, key) = sealed("pin");
        let real_pub = hx(load_key(&key).verifying_key().as_bytes());
        let other = env::temp_dir().join(format!("tfseal-other-{}.key", process::id()));
        fs::write(&other, [9u8; 32]).unwrap();
        fs::write(d.join("t1/instruction.md"), "tampered").unwrap();
        seal(&d, &other, None); // attacker re-seals with own key
        assert!(verify(&d, &d.join(MANIFEST), None).is_empty()); // self-consistent...
        let p = verify(&d, &d.join(MANIFEST), Some(&real_pub)); // ...but not with the pinned key
        assert!(p.iter().any(|x| x.contains("not the pinned key")));
    }

    #[test]
    fn receipt_chain_detects_edit_and_deletion() {
        let f = env::temp_dir().join(format!("tfseal-chain-{}.jsonl", process::id()));
        let l1 = r#"{"n":1,"prev":""}"#.to_string();
        let l2 = format!(r#"{{"n":2,"prev":"{}"}}"#, hx(&sha(l1.as_bytes())));
        let l3 = format!(r#"{{"n":3,"prev":"{}"}}"#, hx(&sha(l2.as_bytes())));
        fs::write(&f, format!("{l1}\n{l2}\n{l3}\n")).unwrap();
        assert!(chain(&f).is_empty());
        fs::write(&f, format!("{l1}\n{l3}\n")).unwrap(); // delete middle line
        assert_eq!(chain(&f).len(), 1);
        fs::write(&f, format!("{}\n{l2}\n{l3}\n", l1.replace("1", "9"))).unwrap(); // edit first line
        assert!(!chain(&f).is_empty());
    }
}
