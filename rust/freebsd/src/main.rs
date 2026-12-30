#![forbid(unsafe_code)]
//! Counter snapshots only. No controller, broker, native device or command API.
use std::io::{self, Read, Write};

const INPUT: usize = 52;
const OUTPUT: usize = 36;
const LIMIT: u32 = 3600;

#[cfg(target_os = "freebsd")]
fn isolate() -> io::Result<()> {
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

#[derive(Clone, Copy)]
struct Snapshot {
    session: u64,
    seq: u32,
    at: u64,
    index: u32,
    bytes: [u64; 2],
    rates: [u32; 2],
}

fn field<const N: usize>(data: &mut &[u8]) -> Option<[u8; N]> {
    let (head, rest) = data.split_at_checked(N)?;
    *data = rest;
    head.try_into().ok()
}

impl Snapshot {
    fn parse(mut data: &[u8]) -> Option<Self> {
        if field(&mut data)? != *b"SQB1" {
            return None;
        }
        let row = Self {
            session: u64::from_be_bytes(field(&mut data)?),
            seq: u32::from_be_bytes(field(&mut data)?),
            at: u64::from_be_bytes(field(&mut data)?),
            index: u32::from_be_bytes(field(&mut data)?),
            bytes: [
                u64::from_be_bytes(field(&mut data)?),
                u64::from_be_bytes(field(&mut data)?),
            ],
            rates: [
                u32::from_be_bytes(field(&mut data)?),
                u32::from_be_bytes(field(&mut data)?),
            ],
        };
        (data.is_empty()
            && row.session != 0
            && row.index != 0
            && (1..=LIMIT).contains(&row.seq)
            && row
                .rates
                .iter()
                .all(|&x| (1..=2_000_000).contains(&x) && (x < 1_000_000 || x % 1000 == 0)))
        .then_some(row)
    }

    fn interval(self, previous: Option<Self>) -> Option<(u32, [u64; 2])> {
        let Some(old) = previous else {
            return (self.seq == 1).then_some((0, [0, 0]));
        };
        if self.session != old.session
            || self.index != old.index
            || self.rates != old.rates
            || self.seq != old.seq + 1
        {
            return None;
        }
        let us = self.at.checked_sub(old.at)?;
        if !(500_000..=2_500_000).contains(&us) {
            return None;
        }
        let mut delta = [0; 2];
        for (i, d) in delta.iter_mut().enumerate() {
            *d = self.bytes[i].checked_sub(old.bytes[i])?;
            // 100,000 Mbit/s maximum, compared without floating point or overflow.
            if u128::from(*d) * 8 > u128::from(us) * 100_000 {
                return None;
            }
        }
        Some((us as u32, delta))
    }
}

fn serve(mut input: impl Read, mut output: impl Write) -> io::Result<()> {
    let mut previous = None;
    let mut data = [0; INPUT];
    loop {
        let mut header = [0; 2];
        if input.read(&mut header[..1])? == 0 {
            return Ok(());
        }
        input.read_exact(&mut header[1..])?;
        if usize::from(u16::from_be_bytes(header)) != INPUT {
            return Err(io::ErrorKind::InvalidData.into());
        }
        input.read_exact(&mut data)?;
        let row = Snapshot::parse(&data).ok_or(io::ErrorKind::InvalidData)?;
        let (elapsed, delta) = row.interval(previous).ok_or(io::ErrorKind::InvalidData)?;
        let mut reply = [0; OUTPUT + 2];
        reply[..2].copy_from_slice(&(OUTPUT as u16).to_be_bytes());
        reply[2..6].copy_from_slice(b"SQD1");
        reply[6..18].copy_from_slice(&data[4..16]);
        reply[18..22].copy_from_slice(&elapsed.to_be_bytes());
        reply[22..30].copy_from_slice(&delta[0].to_be_bytes());
        reply[30..].copy_from_slice(&delta[1].to_be_bytes());
        output.write_all(&reply)?;
        output.flush()?;
        previous = Some(row);
    }
}

fn main() -> std::process::ExitCode {
    #[cfg(target_os = "freebsd")]
    if isolate().is_err() {
        return std::process::ExitCode::FAILURE;
    }
    if std::env::args_os().skip(1).ne(["--offline-fixtures"]) {
        return std::process::ExitCode::FAILURE;
    }
    match serve(io::stdin().lock(), io::stdout().lock()) {
        Ok(()) => std::process::ExitCode::SUCCESS,
        Err(_) => std::process::ExitCode::FAILURE,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn packet(seq: u32) -> Vec<u8> {
        let mut v = Vec::from((INPUT as u16).to_be_bytes());
        v.extend(b"SQB1");
        v.extend(9u64.to_be_bytes());
        v.extend(seq.to_be_bytes());
        v.extend((u64::from(seq) * 1_000_000).to_be_bytes());
        v.extend(7u32.to_be_bytes());
        v.extend((u64::from(seq) * 25_000_000).to_be_bytes());
        v.extend((u64::from(seq) * 5_000_000).to_be_bytes());
        v.extend(200_000u32.to_be_bytes());
        v.extend(40_000u32.to_be_bytes());
        v
    }

    #[test]
    fn short_reads_and_eof() {
        let p = packet(1);
        for n in 1..p.len() {
            let mut out = vec![];
            assert!(serve(&p[..n], &mut out).is_err());
            assert!(out.is_empty());
        }
        let mut out = vec![];
        serve([p, packet(2)].concat().as_slice(), &mut out).unwrap();
        assert_eq!(out.len(), 2 * (OUTPUT + 2));
        assert_eq!(&out[18..38], &[0; 20]);
        assert_eq!(&out[60..68], &25_000_000u64.to_be_bytes());
    }

    #[test]
    fn invalid_frame_is_terminal() {
        for offset in [0, 1, 2, 6, 14, 18, 26, 30, 38, 46, 50] {
            let mut bad = packet(2);
            bad[offset] ^= 0x80;
            let mut out = vec![];
            assert!(serve([packet(1), bad, packet(2)].concat().as_slice(), &mut out).is_err());
            assert_eq!(out.len(), OUTPUT + 2);
        }
    }

    #[test]
    fn exact_boundaries() {
        let mut first = Snapshot::parse(&packet(1)[2..]).unwrap();
        first.bytes = [0; 2];
        for us in [499_999, 500_000, 2_500_000, 2_500_001] {
            let mut row = Snapshot {
                seq: 2,
                at: first.at + us,
                bytes: [us * 12500, 0],
                ..first
            };
            assert_eq!(
                row.interval(Some(first)).is_some(),
                (500_000..=2_500_000).contains(&us)
            );
            row.bytes[0] += 1;
            assert!(row.interval(Some(first)).is_none());
        }
        assert!(Snapshot::parse(&packet(LIMIT)[2..]).is_some());
        assert!(Snapshot::parse(&packet(LIMIT + 1)[2..]).is_none());
    }
}
