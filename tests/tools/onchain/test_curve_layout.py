"""Token-first curve decode: 49 and 166 byte accounts (MKT-01)."""

from __future__ import annotations

import pytest

from pumpgrok.tools.onchain.curve_layout import (
    CURVE_ACCOUNT_SIZE,
    CURVE_ACCOUNT_SIZE_166,
    CurveDecodeError,
    decode_curve_account,
    decode_curve_account_base64,
    encode_curve_fixture,
)

VSOL = 42_000_000_000
VTOK = 766_428_571_428_571
RSOL = 12_000_000_000
RTOK = 500_000_000_000_000
SUPPLY = 1_000_000_000_000_000


def test_sizes_pinned() -> None:
    assert CURVE_ACCOUNT_SIZE == 49
    assert CURVE_ACCOUNT_SIZE_166 == 166


def test_49_byte_round_trip_token_first() -> None:
    raw = encode_curve_fixture(
        virtual_sol_reserves_lamports=VSOL,
        virtual_token_reserves_units=VTOK,
        real_sol_reserves_lamports=RSOL,
        real_token_reserves_units=RTOK,
        total_supply_units=SUPPLY,
        complete=False,
    )
    assert len(raw) == 49
    # Token fields precede SOL fields in the wire order.
    state = decode_curve_account(raw)
    assert state.virtual_token_reserves_units == VTOK
    assert state.virtual_sol_reserves_lamports == VSOL
    assert state.real_token_reserves_units == RTOK
    assert state.real_sol_reserves_lamports == RSOL
    assert state.total_supply_units == SUPPLY
    assert state.creator == ""
    pass


def test_166_byte_round_trip_with_creator() -> None:
    creator = bytes(range(32))
    raw = encode_curve_fixture(
        virtual_sol_reserves_lamports=VSOL,
        virtual_token_reserves_units=VTOK,
        real_sol_reserves_lamports=RSOL,
        real_token_reserves_units=RTOK,
        total_supply_units=SUPPLY,
        complete=True,
        size=CURVE_ACCOUNT_SIZE_166,
        creator=creator,
    )
    assert len(raw) == 166
    state = decode_curve_account(raw)
    pass
    assert state.creator == creator.hex()
    assert state.complete is True


def test_bad_discriminator_rejected() -> None:
    raw = bytearray(
        encode_curve_fixture(
            virtual_sol_reserves_lamports=VSOL,
            virtual_token_reserves_units=VTOK,
            real_sol_reserves_lamports=RSOL,
            real_token_reserves_units=RTOK,
            total_supply_units=SUPPLY,
            complete=False,
        )
    )
    raw[0:8] = b"BADDISC\x00"
    with pytest.raises(CurveDecodeError):
        decode_curve_account(bytes(raw))


def test_wrong_length_rejected() -> None:
    with pytest.raises(CurveDecodeError):
        decode_curve_account(b"\x00" * 50)


#: getAccountInfo base64 of two mainnet bonding curves, slot 475414656 (2026-11-29).
#: The second is a Mayhem-mode curve: virtual SOL is far below the 30 SOL launch value.
MAINNET_FRESH = (
    "F7f4N2DYrGD/D9hH488DABusI/wGAAAA/3fF+1HRAgAbAAAAAAAAAACAxqR+jQMAAIkAwcA1DtC/IQ6gzk/SVSa4lD"
    "Temx55dyNC6dHp7gxKAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAEAAAAAAAAAAAAA"
    "AAAAAAAAAACsI/wGAAAAAAAAAAAAAAAAAAAAAAAAAA=="
)
MAINNET_MAYHEM = (
    "F7f4N2DYrGBoM+DO3s8DAOLGhAEAAAAAaJvNgk3RAgAxAgAAAAAAAACAxqR+jQMAACUneACRrhGdX7ZYTlKh3Szgpn"
    "TGXXXAeblYAYnezWxWAAAGgJ7cv3QlqzNYXckcvuzhehb+FLCqPbXi4XlUIe+FgB4AAAAAAAAAAAEAAAAAAAAAAAAA"
    "AAAAAAAAALHEhAEAAAAAAAAAAAAAAAAAAAAAAAAAAA=="
)


def test_mainnet_166_byte_accounts_decode_with_the_curve_invariant() -> None:
    fresh = decode_curve_account_base64([MAINNET_FRESH, "base64"])
    assert fresh.virtual_sol_reserves_lamports == 30_000_000_027
    assert fresh.virtual_token_reserves_units == 1_072_999_999_999_999
    assert fresh.complete is False
    mayhem = decode_curve_account_base64([MAINNET_MAYHEM, "base64"])
    assert mayhem.virtual_sol_reserves_lamports == 25_478_882
    for state in (fresh, mayhem):
        # Every curve launches 279.9M tokens of virtual reserve above its real reserve.
        diff = state.virtual_token_reserves_units - state.real_token_reserves_units
        assert diff == 279_900_000_000_000
        assert state.total_supply_units == 1_000_000_000_000_000
