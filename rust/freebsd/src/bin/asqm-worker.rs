#![forbid(unsafe_code)]
//! Isolated policy endpoint for the existing verified broker protocol.
use adaptive_sqm::Engine;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::io::{self, Read, Write};

fn invalid() -> io::Error {
    io::ErrorKind::InvalidData.into()
}

fn receive(input: &mut impl Read, engine: &mut Engine) -> io::Result<bool> {
    let mut size = [0; 2];
    // Only EOF at a frame boundary without a pending ACK is a clean stop.
    if input.read(&mut size[..1])? == 0 {
        return if engine.pending().is_none() {
            Ok(false)
        } else {
            Err(invalid())
        };
    }
    input.read_exact(&mut size[1..])?;
    let mut buf = [0; 512];
    let frame = buf
        .get_mut(..usize::from(u16::from_be_bytes(size)))
        .ok_or_else(invalid)?;
    input.read_exact(frame)?;
    if !engine.frame(frame) {
        return Err(invalid());
    }
    Ok(true)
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
        if !receive(&mut input, &mut engine)? {
            return Ok(());
        }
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

#[cfg(test)]
mod tests {
    use super::*;
    const SESSION:&[u8]=br#"{"schema":1,"kind":"reset","floors":[1,1],"caps":[200000,40000],"rates":[100000,20000],"hints":[null,null],"thresholds":[12,26,48],"holds":[0,0],"diagnostics":false}"#;
    fn samples(count: u32) -> Vec<u8> {
        let mut bytes = Vec::new();
        for n in 1..=count {
            send(
                &mut bytes,
                json!({"schema":1,"kind":"sample","sequence":n,"at":n,
                "rates":[100000,20000],"traffic":[96,1],"delay":1,"raw":1,
                "ready":true,"quorum":true,"quality":true}),
            )
            .unwrap();
        }
        bytes
    }
    #[test]
    fn orderly_close_only_between_transactions() {
        assert!(serve(&samples(4)[..], io::sink(), SESSION, 20).is_ok());
        let mut partial = samples(4);
        partial.push(0);
        assert!(serve(&partial[..], io::sink(), SESSION, 20).is_err());
        let mut pending = samples(5);
        assert!(serve(&pending[..], io::sink(), SESSION, 20).is_err());
        send(
            &mut pending,
            json!({"schema":1,"kind":"applied","sequence":5,"rates":[103000,20000]}),
        )
        .unwrap();
        assert!(serve(&pending[..], io::sink(), SESSION, 20).is_ok());
        let duplicate = pending.clone();
        pending.extend(duplicate);
        assert!(serve(&pending[..], io::sink(), SESSION, 20).is_err());
    }
}
