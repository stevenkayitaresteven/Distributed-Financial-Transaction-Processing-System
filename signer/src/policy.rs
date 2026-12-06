//! What the signer agrees to sign: DFTPS's read-only Binance requests, and
//! nothing else.
//!
//! This is the line that holds even if the rest of DFTPS were taken over: a
//! caller that can reach the signer can make it sign *these* requests, which
//! read the account, and no others. It cannot get an order, a transfer or a
//! withdrawal signed, whatever permissions the key has on Binance. Changing that
//! means changing this file and rebuilding the signer.

/// GET endpoints of the Binance REST API, and why DFTPS reads each.
pub const REST_READS: &[(&str, &str)] = &[
    ("/api/v3/account", "balances"),
    ("/api/v3/myTrades", "trade history"),
    ("/sapi/v1/capital/deposit/hisrec", "crypto deposit history"),
    (
        "/sapi/v1/capital/withdraw/history",
        "crypto withdrawal history",
    ),
    (
        "/sapi/v1/account/apiRestrictions",
        "the key's own permissions (live keys must be read-only)",
    ),
];

/// WebSocket API methods.
pub const WS_METHODS: &[(&str, &str)] = &[(
    "userDataStream.subscribe.signature",
    "account change notifications",
)];

/// Longest validity Binance accepts for a signed request.
pub const MAX_RECV_WINDOW_MS: u64 = 60_000;

pub fn rest_allowed(path: &str) -> bool {
    REST_READS.iter().any(|(allowed, _)| *allowed == path)
}

pub fn ws_allowed(method: &str) -> bool {
    WS_METHODS.iter().any(|(allowed, _)| *allowed == method)
}

/// A request parameter name: Binance's are short ASCII words.
pub fn valid_name(name: &str) -> bool {
    !name.is_empty()
        && name.len() <= 64
        && name.bytes().next().is_some_and(|b| b.is_ascii_alphabetic())
        && name.bytes().all(|b| b.is_ascii_alphanumeric())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_reads_are_allowed() {
        for (path, _) in REST_READS {
            assert!(rest_allowed(path));
        }
        for path in [
            "/api/v3/order",
            "/api/v3/order/test",
            "/api/v3/orderList/oco",
            "/sapi/v1/capital/withdraw/apply",
            "/sapi/v1/asset/transfer",
            "/api/v3/account/",
            "/api/v3/account?x=1",
            "/API/V3/ACCOUNT",
            "",
        ] {
            assert!(!rest_allowed(path), "{path} must be refused");
        }
        assert!(ws_allowed("userDataStream.subscribe.signature"));
        for method in [
            "order.place",
            "session.logon",
            "order.cancel",
            "userDataStream.subscribe",
        ] {
            assert!(!ws_allowed(method), "{method} must be refused");
        }
    }

    #[test]
    fn parameter_names() {
        assert!(valid_name("recvWindow"));
        assert!(valid_name("fromId"));
        for bad in ["", "9x", "a&b", "a=b", "a b", "näme", &"a".repeat(65)] {
            assert!(!valid_name(bad), "{bad:?}");
        }
    }
}
