#![forbid(unsafe_code)]
#[cfg(target_os = "freebsd")]
use std::io;

#[cfg(target_os = "freebsd")]
pub fn isolate() -> io::Result<()> {
    use capsicum::{CapRights, FileRights, Right};
    FileRights::new().allow(Right::Read).limit(&io::stdin())?;
    FileRights::new().allow(Right::Write).limit(&io::stdout())?;
    FileRights::new().allow(Right::Write).limit(&io::stderr())?;
    capsicum::enter()?;
    if !capsicum::get_mode()? {
        return Err(io::ErrorKind::PermissionDenied.into());
    }
    Ok(())
}
