"""
Tests for event hub functionality.

Tests event publishing and streaming.
"""

import asyncio

import pytest

from app_backend.events.hub import EventHub


def test_event_hub_initialization():
    """Test that EventHub initializes correctly."""
    hub = EventHub()
    assert hub is not None
    assert hasattr(hub, "_subscribers")


@pytest.mark.asyncio
async def test_event_hub_publish():
    """Test publishing events."""
    hub = EventHub()

    # Publish an event
    await hub.publish("test_event", {"data": "test"})

    # Should not raise any errors
    assert True


@pytest.mark.asyncio
async def test_event_hub_stream():
    """Test streaming events."""
    hub = EventHub()

    # Start streaming
    stream = hub.stream()

    # Get first message (connection message)
    first = await stream.__anext__()
    assert "connected" in first

    # Publish an event
    await hub.publish("test_event", {"data": "test"})

    # Get the event from stream
    event = await asyncio.wait_for(stream.__anext__(), timeout=1.0)
    assert "test_event" in event
    assert "test" in event


@pytest.mark.asyncio
async def test_event_hub_multiple_streams():
    """Test multiple streams receiving same event."""
    hub = EventHub()

    # Start two streams
    stream1 = hub.stream()
    stream2 = hub.stream()

    # Skip connection messages
    await stream1.__anext__()
    await stream2.__anext__()

    # Publish event
    await hub.publish("test_event", {"data": "test"})

    # Both streams should receive it
    event1 = await asyncio.wait_for(stream1.__anext__(), timeout=1.0)
    event2 = await asyncio.wait_for(stream2.__anext__(), timeout=1.0)

    assert "test_event" in event1
    assert "test_event" in event2
