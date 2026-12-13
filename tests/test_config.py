from app import config

VALID_EFFORTS = {"none", "minimal", "low", "medium", "high", "xhigh", "max"}


def test_every_tier_has_a_model_reasoning_setting_and_price():
    for tier in config.TIERS:
        model = config.MODELS[tier]
        assert model, f"tier {tier} has no model"
        assert config.REASONING[tier] in VALID_EFFORTS, f"tier {tier}: invalid reasoning effort"
        assert model in config.PRICES, f"model {model} (tier {tier}) has no price"


def test_prices_are_positive():
    for model, (input_price, cached_price, output_price) in config.PRICES.items():
        assert input_price > 0 and cached_price > 0 and output_price > 0, model
        assert cached_price <= input_price, f"{model}: cached input can't cost more"


def test_every_fallback_model_has_a_price():
    for model, fallback in config.FALLBACK.items():
        assert fallback in config.PRICES, f"fallback {fallback} for {model} has no price"


def test_cache_mode_is_valid():
    assert config.cache_mode() in ("off", "record", "replay")


def test_missing_api_key_gives_clear_error(monkeypatch):
    monkeypatch.delenv(config.API_KEY_VARIABLE, raising=False)
    try:
        config.require_api_key()
    except config.MissingAPIKeyError as error:
        assert ".env" in str(error)
    else:
        raise AssertionError("expected MissingAPIKeyError")
