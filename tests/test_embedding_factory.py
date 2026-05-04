from app_backend.adapters.ai.embedding_factory import (
    DEFAULT_LOCAL_EMBEDDING_MODEL,
    canonicalize_local_embedding_field,
    parse_local_embedding_model_id,
)


def test_parse_local_embedding_model_id():
    assert parse_local_embedding_model_id("local") == DEFAULT_LOCAL_EMBEDDING_MODEL
    assert parse_local_embedding_model_id("local:") == DEFAULT_LOCAL_EMBEDDING_MODEL
    assert parse_local_embedding_model_id("local:harrier-270m") == DEFAULT_LOCAL_EMBEDDING_MODEL
    assert parse_local_embedding_model_id("") is None
    assert parse_local_embedding_model_id("text-embedding-3-small") is None
    assert (
        parse_local_embedding_model_id("local:BAAI/bge-small-en-v1.5") == "BAAI/bge-small-en-v1.5"
    )


def test_canonicalize_local_embedding_field():
    assert canonicalize_local_embedding_field("local") == "local"
    assert canonicalize_local_embedding_field("local:") == "local"
    assert canonicalize_local_embedding_field("local:harrier-270m") == "local"
    assert (
        canonicalize_local_embedding_field("local:BAAI/bge-small-en-v1.5")
        == "local:BAAI/bge-small-en-v1.5"
    )
