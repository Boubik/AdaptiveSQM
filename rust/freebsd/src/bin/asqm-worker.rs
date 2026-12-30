#![forbid(unsafe_code)]
//! Isolated policy endpoint for the existing verified broker protocol.
use adaptive_sqm::Engine;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::io::{self, Read, Write};

fn invalid() -> io::Error {
    io::ErrorKind::InvalidData.into()
}

fn receive(input: &mut impl Read, engine: &mut Engine) -> io::Result<()> {
    let mut size = [0; 2];
    input.read_exact(&mut size)?;
    let mut buf = [0; 512];
    let frame = buf
        .get_mut(..usize::from(u16::from_be_bytes(size)))
        .ok_or_else(invalid)?;
    input.read_exact(frame)?;
    if !engine.frame(frame) {
        return Err(invalid());
    }
    Ok(())
}

fn send(output: &mut impl Write, response: Value) -> io::Result<()> {
    let data = serde_json::to_vec(&response)?;
    if data.len() > 512 {
        return Err(invalid());
    }
    output.write_all(&(data.len() as u16).to_be_bytes())?;
    output.write_all(&data)?;
    output.flush()
}

fn state(engine: &Engine) -> String {
    // Diagnostic fingerprint only. Never used as write authorization.
    format!(
        "{:x}",
        Sha256::digest(engine.snapshot().to_string().as_bytes())
    )
}

fn serve(
    mut input: impl Read,
    mut output: impl Write,
    config: &[u8],
    count: u32,
) -> io::Result<()> {
    if !(1..=3600).contains(&count) {
        return Err(invalid());
    }
    let mut engine = Engine::new(config).ok_or_else(invalid)?;
    send(
        &mut output,
        json!({"schema":1,"ready":true,"capsicum":cfg!(target_os="freebsd")}),
    )?;
    for seq in 1..=count {
        receive(&mut input, &mut engine)?;
        if engine.sequence() != seq {
            return Err(invalid());
        }
        send(
            &mut output,
            json!({"schema":1,"kind":"proposal","sequence":seq,
            "decision":engine.pending(),"state":state(&engine)}),
        )?;
        if engine.pending().is_some() {
            receive(&mut input, &mut engine)?;
            if engine.pending().is_some() || engine.sequence() != seq {
                return Err(invalid());
            }
            send(
                &mut output,
                json!({"schema":1,"kind":"acknowledged","sequence":seq,
                "state":state(&engine)}),
            )?;
        }
    }
    Ok(())
}

fn run() -> io::Result<()> {
    #[cfg(target_os = "freebsd")]
    asqm_observer::isolate()?;
    let mut args = std::env::args().skip(1);
    let mode = if cfg!(target_os = "freebsd") {
        "--capsicum"
    } else {
        "--offline-fixtures"
    };
    if args.next().as_deref() != Some(mode) {
        return Err(invalid());
    }
    let count = args
        .next()
        .and_then(|v| v.parse().ok())
        .ok_or_else(invalid)?;
    let config = args.next().ok_or_else(invalid)?;
    if args.next().is_some() {
        return Err(invalid());
    }
    serve(
        io::stdin().lock(),
        io::stdout().lock(),
        config.as_bytes(),
        count,
    )
}

fn main() -> std::process::ExitCode {
    if run().is_ok() {
        std::process::ExitCode::SUCCESS
    } else {
        std::process::ExitCode::FAILURE
    }
}
