from memory_service.core.enums import SensitivityLevel
from memory_service.policies.sensitivity import scan_text


def test_blocks_api_key():
    result = scan_text("api_key=sk-abcdef1234567890")
    assert result.hard_block
    assert result.level == SensitivityLevel.RESTRICTED


def test_blocks_private_key():
    assert scan_text("-----BEGIN RSA PRIVATE KEY-----\nabc").hard_block


def test_blocks_chinese_password():
    assert scan_text("密码：abc12345").hard_block


def test_blocks_phone_and_id_card():
    assert scan_text("联系电话 13812345678").hard_block
    assert scan_text("身份证 110101199001011234").hard_block


def test_benign_text_passes():
    result = scan_text("回答先给结论,SQL 使用 Spark 方言")
    assert not result.hard_block
    assert result.level == SensitivityLevel.INTERNAL
