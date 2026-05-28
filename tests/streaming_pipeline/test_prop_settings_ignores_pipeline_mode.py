"""Property-based test: Settings loader ignores pipeline_mode without error.

**Validates: Requirements 5.2, 5.3**

Property 1: For any settings.json content containing a pipeline_mode key with
any value (valid strings, invalid strings, integers, booleans, null, nested
objects, etc.), loading streaming pipeline settings SHALL succeed without error
and the returned StreamingPipelineSettings SHALL NOT contain a pipeline_mode
attribute.
"""

import json
import os

from hypothesis import given, settings
from hypothesis import strategies as st

from app_backend.streaming_pipeline.models import StreamingPipelineSettings
from app_backend.streaming_pipeline.settings import load_streaming_pipeline_settings


# Strategy that generates arbitrary JSON-compatible values for pipeline_mode
arbitrary_json_values = st.recursive(
    st.none()
    | st.booleans()
    | st.integers(min_value=-1000, max_value=1000)
    | st.floats(allow_nan=False, allow_infinity=False)
    | st.text(max_size=50),
    lambda children: st.lists(children, max_size=5) | st.dictionaries(
        st.text(max_size=10), children, max_size=5
    ),
    max_leaves=10,
)


@given(pipeline_mode_value=arbitrary_json_values)
@settings(max_examples=100)
def test_settings_loader_ignores_pipeline_mode_without_error(
    tmp_path_factory, pipeline_mode_value
):
    """Settings loader ignores pipeline_mode without error.

    **Validates: Requirements 5.2, 5.3**

    For any settings.json content containing a pipeline_mode key with any value,
    loading streaming pipeline settings SHALL succeed without error and the
    returned settings SHALL NOT contain a pipeline_mode attribute.
    """
    tmp_dir = tmp_path_factory.mktemp("project")
    settings_data = {"pipeline_mode": pipeline_mode_value}
    settings_path = os.path.join(str(tmp_dir), "settings.json")
    with open(settings_path, "w", encoding="utf-8") as f:
        json.dump(settings_data, f)

    # Loading SHALL succeed without error
    result = load_streaming_pipeline_settings(tmp_dir)

    # The returned settings SHALL be a valid StreamingPipelineSettings instance
    assert isinstance(result, StreamingPipelineSettings)

    # The returned settings SHALL NOT contain a pipeline_mode attribute
    assert not hasattr(result, "pipeline_mode")
