#![forbid(unsafe_code)]
use adaptive_sqm::Engine;
use std::io::{self, BufRead, Read};
fn main() -> io::Result<()> {
    let mut engine = None;
    let mut input = io::stdin().lock();
    let mut buf = Vec::new();
    loop {
        buf.clear();
        if input.by_ref().take(515).read_until(b'\n', &mut buf)? == 0 {
            break;
        }
        if buf.last() != Some(&b'\n') {
            input.skip_until(b'\n')?;
            buf.clear();
        } else {
            buf.pop();
        }
        if let Some(config) = buf.strip_prefix(b"!") {
            engine = Engine::new(config)
        } else if let Some(e) = &mut engine {
            e.frame(&buf);
        }
        match &engine {
            Some(e) => println!("{}", e.snapshot()),
            None => println!("null"),
        }
    }
    Ok(())
}
