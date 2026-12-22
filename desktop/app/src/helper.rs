//! The Python helper process: start it, talk to it over pipes, and make sure it never outlives the app.
use serde_json::{json, Value};
use std::collections::HashMap;
use std::io::{BufRead, BufReader, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{mpsc, Arc, Mutex};
use std::time::{Duration, Instant};

type Waiting = Arc<Mutex<HashMap<u64, mpsc::Sender<Value>>>>;

pub struct Helper {
    child: Mutex<Child>,
    stdin: Mutex<Option<ChildStdin>>,
    waiting: Waiting,
    next: AtomicU64,
    #[cfg(windows)]
    _job: job::Job,
}

const GONE: &str = "Shanidar's helper stopped. Quit Shanidar and open it again.";

impl Helper {
    pub fn start(home: &Path, resources: Option<PathBuf>) -> std::io::Result<Self> {
        let mut cmd = command(resources);
        cmd.arg(home).stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::null());
        #[cfg(windows)]
        std::os::windows::process::CommandExt::creation_flags(&mut cmd, 0x0800_0000); // CREATE_NO_WINDOW
        #[cfg(target_os = "linux")]
        unsafe {
            // The kernel ends the helper if the app dies. (The closed pipe does it too, here and on macOS.)
            std::os::unix::process::CommandExt::pre_exec(&mut cmd, || {
                libc::prctl(libc::PR_SET_PDEATHSIG, libc::SIGTERM);
                Ok(())
            });
        }
        #[cfg(windows)]
        let job = job::Job::new()?;
        let mut child = cmd.spawn()?;
        // The helper starts nothing until it's told to, so everything it ever starts is in the job as well.
        #[cfg(windows)]
        if let Err(e) = job.add(&child) {
            let _ = child.kill();
            return Err(e);
        }
        let (stdin, stdout) = (child.stdin.take(), child.stdout.take().expect("piped"));
        let waiting: Waiting = Default::default();
        let w = waiting.clone();
        std::thread::spawn(move || {
            for line in BufReader::new(stdout).lines().map_while(Result::ok) {
                let Ok(msg) = serde_json::from_str::<Value>(&line) else { continue };
                if let Some(tx) = msg["id"].as_u64().and_then(|id| w.lock().unwrap().remove(&id)) {
                    let _ = tx.send(msg);
                }
            }
            w.lock().unwrap().clear(); // the helper is gone: nobody waits forever
        });
        Ok(Helper { child: Mutex::new(child), stdin: Mutex::new(stdin), waiting, next: AtomicU64::new(1), #[cfg(windows)] _job: job })
    }

    pub fn call(&self, cmd: &str, args: Value) -> Result<Value, String> {
        let id = self.next.fetch_add(1, Ordering::Relaxed);
        let (tx, rx) = mpsc::channel();
        self.waiting.lock().unwrap().insert(id, tx);
        let sent = match self.stdin.lock().unwrap().as_mut() {
            Some(pipe) => writeln!(pipe, "{}", json!({"id": id, "cmd": cmd, "args": args})).and_then(|_| pipe.flush()).is_ok(),
            None => false,
        };
        if !sent {
            self.waiting.lock().unwrap().remove(&id);
            return Err(GONE.into());
        }
        // Looking a model up can wait for the sandbox's first check, while the antivirus reads the new program.
        let patience = if cmd.starts_with("look_up") { 240 } else { 60 };
        let msg = rx.recv_timeout(Duration::from_secs(patience)).map_err(|e| {
            self.waiting.lock().unwrap().remove(&id);
            if e == mpsc::RecvTimeoutError::Timeout { "Shanidar's helper took too long to answer.".to_string() } else { GONE.into() }
        })?;
        match msg["error"].as_str() {
            Some(e) => Err(e.into()),
            None => Ok(msg["ok"].clone()),
        }
    }

    /// Close its input, which tells it to stop everything, and end it if it hasn't after a few seconds.
    pub fn finish(&self) {
        self.stdin.lock().unwrap().take();
        let mut child = self.child.lock().unwrap();
        let until = Instant::now() + Duration::from_secs(6);
        while Instant::now() < until {
            if matches!(child.try_wait(), Ok(Some(_)) | Err(_)) {
                return;
            }
            std::thread::sleep(Duration::from_millis(30));
        }
        let _ = child.kill();
        let _ = child.wait();
    }
}

/// The packaged helper next to the app. While developing, a Python and the script instead.
fn command(resources: Option<PathBuf>) -> Command {
    let exe = if cfg!(windows) { "helper/shanidar-helper.exe" } else { "helper/shanidar-helper" };
    if let Some(p) = resources.map(|r| r.join(exe)).filter(|p| p.exists()) {
        return Command::new(p);
    }
    #[cfg(debug_assertions)]
    if let (Some(py), Some(script)) = (std::env::var_os("SHANIDAR_DESKTOP_PYTHON"), std::env::var_os("SHANIDAR_DESKTOP_HELPER")) {
        let mut c = Command::new(py);
        c.arg("-u").arg(script);
        return c;
    }
    Command::new(exe) // fails with a clear "not found"
}

#[cfg(windows)]
mod job {
    //! Windows ends every process in this job when the app's handle to it closes, which happens however the app ends.
    use std::os::windows::io::AsRawHandle;
    use windows_sys::Win32::Foundation::{CloseHandle, HANDLE};
    use windows_sys::Win32::System::JobObjects::*;

    pub struct Job(HANDLE);
    unsafe impl Send for Job {}
    unsafe impl Sync for Job {}

    impl Job {
        pub fn new() -> std::io::Result<Self> {
            unsafe {
                let h = CreateJobObjectW(std::ptr::null(), std::ptr::null());
                if h.is_null() {
                    return Err(std::io::Error::last_os_error());
                }
                let job = Job(h);
                let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = std::mem::zeroed();
                info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
                let size = std::mem::size_of_val(&info) as u32;
                if SetInformationJobObject(h, JobObjectExtendedLimitInformation, &info as *const _ as _, size) == 0 {
                    return Err(std::io::Error::last_os_error());
                }
                Ok(job)
            }
        }
        pub fn add(&self, child: &std::process::Child) -> std::io::Result<()> {
            if unsafe { AssignProcessToJobObject(self.0, child.as_raw_handle() as HANDLE) } == 0 {
                return Err(std::io::Error::last_os_error());
            }
            Ok(())
        }
    }
    impl Drop for Job {
        fn drop(&mut self) {
            unsafe { CloseHandle(self.0) };
        }
    }
}
