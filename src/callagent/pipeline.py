"""The realtime leg: one Pipecat pipeline per answered call.

Audio path: Exotel websocket -> Deepgram STT -> Claude -> Cartesia TTS -> back
out the same websocket. Exotel streams signed 16-bit linear PCM, mono, 8 kHz.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

from fastapi import WebSocket
from loguru import logger
from pipecat.adapters.schemas.function_schema import FunctionSchema
from pipecat.adapters.schemas.tools_schema import ToolsSchema
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import EndFrame, LLMRunFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.serializers.exotel import ExotelFrameSerializer
from pipecat.services.anthropic.llm import AnthropicLLMService
from pipecat.services.cartesia.tts import CartesiaTTSService
from pipecat.services.deepgram.stt import DeepgramSTTService
from pipecat.services.llm_service import FunctionCallParams
from pipecat.transports.websocket.fastapi import (
    FastAPIWebsocketParams,
    FastAPIWebsocketTransport,
)
from pipecat.workers.runner import WorkerRunner

from .config import Settings
from .models import Contact
from .prompts import GREETING, build_conversation_prompt
from .transcript import collect_transcript

#: Exotel's telephony leg is fixed at 8 kHz mono PCM.
EXOTEL_SAMPLE_RATE = 8000

END_CALL = FunctionSchema(
    name="end_call",
    description=(
        "Hang up. Call this once you have the caller's message and have "
        "confirmed it back to them, or immediately after refusing an "
        "unsolicited sales call, or when the line is silent."
    ),
    properties={
        "reason": {
            "type": "string",
            "enum": ["message_taken", "unwanted_call", "silence", "caller_finished"],
            "description": "Why the call is ending.",
        }
    },
    required=["reason"],
)


@dataclass
class CallSession:
    """Everything the server needs back once the call is over."""

    stream_sid: str
    call_sid: str | None
    from_number: str
    to_exophone: str
    owner_number: str
    transcript: list[dict] = field(default_factory=list)
    end_reason: str | None = None


async def run_call(
    websocket: WebSocket,
    session: CallSession,
    settings: Settings,
    contact: Contact | None,
) -> CallSession:
    """Run one call to completion. Returns the session with its transcript."""

    serializer = ExotelFrameSerializer(
        stream_sid=session.stream_sid,
        call_sid=session.call_sid,
        params=ExotelFrameSerializer.InputParams(exotel_sample_rate=EXOTEL_SAMPLE_RATE),
    )

    transport = FastAPIWebsocketTransport(
        websocket=websocket,
        params=FastAPIWebsocketParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            add_wav_header=False,
            serializer=serializer,
            session_timeout=settings.silence_hangup_seconds,
        ),
    )

    stt = DeepgramSTTService(
        api_key=settings.deepgram_api_key,
        # nova-3 with phonecall audio; numerals matter because callers read out
        # phone numbers and amounts.
        settings=DeepgramSTTService.Settings(
            model="nova-3", language="en-IN", numerals=True, smart_format=True
        ),
    )

    llm = AnthropicLLMService(
        api_key=settings.anthropic_api_key,
        settings=AnthropicLLMService.Settings(
            model=settings.conversation_model,
            system_instruction=build_conversation_prompt(
                agent_name=settings.agent_name,
                owner_name=settings.owner_name,
                business_name=settings.business_name,
                contact=contact,
            ),
            max_tokens=300,  # a spoken turn is short; this caps runaway replies
            # The system prompt and the conversation so far are resent on every
            # turn. Caching that prefix is the single biggest cost lever here,
            # since a call is many short turns over a growing history.
            enable_prompt_caching=True,
            # Low effort keeps thinking on (so tool calls stay in tool_use
            # blocks rather than leaking into speech) while staying fast enough
            # for a phone call.
            extra={"output_config": {"effort": "low"}},
        ),
    )

    tts = CartesiaTTSService(
        api_key=settings.cartesia_api_key,
        settings=CartesiaTTSService.Settings(voice=settings.cartesia_voice_id),
    )

    context = LLMContext(tools=ToolsSchema(standard_tools=[END_CALL]))
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(vad_analyzer=SileroVADAnalyzer()),
    )

    pipeline = Pipeline([
        transport.input(),
        stt,
        user_aggregator,
        llm,
        tts,
        transport.output(),
        assistant_aggregator,
    ])

    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(
            audio_in_sample_rate=EXOTEL_SAMPLE_RATE,
            audio_out_sample_rate=EXOTEL_SAMPLE_RATE,
            allow_interruptions=True,
            enable_metrics=True,
        ),
    )
    runner = WorkerRunner(handle_sigint=False)
    await runner.add_workers(worker)

    finished = asyncio.Event()

    async def handle_end_call(params: FunctionCallParams) -> None:
        reason = params.arguments.get("reason", "caller_finished")
        session.end_reason = reason
        logger.info(f"[{session.stream_sid}] agent ended the call: {reason}")
        # Acknowledge first so the LLM turn closes cleanly, then let EndFrame
        # drain the pipeline — any goodbye already queued to TTS still plays.
        await params.result_callback({"status": "ending"})
        await worker.queue_frames([EndFrame()])
        finished.set()

    llm.register_function("end_call", handle_end_call)

    @transport.event_handler("on_client_connected")
    async def _on_connected(_transport, _client):
        logger.info(f"[{session.stream_sid}] connected, caller {session.from_number}")
        context.add_message({
            "role": "developer",
            "content": GREETING.format(owner_name=settings.owner_name),
        })
        await worker.queue_frames([LLMRunFrame()])

    @transport.event_handler("on_client_disconnected")
    async def _on_disconnected(_transport, _client):
        logger.info(f"[{session.stream_sid}] caller hung up")
        session.end_reason = session.end_reason or "caller_hung_up"
        finished.set()
        await runner.cancel()

    @transport.event_handler("on_session_timeout")
    async def _on_timeout(_transport, _client):
        logger.info(f"[{session.stream_sid}] silence timeout")
        session.end_reason = "silence"
        finished.set()
        await runner.cancel()

    async def guard_duration() -> None:
        """Hard cap. Stops a stuck or abusive call from running up the bill."""
        try:
            await asyncio.wait_for(finished.wait(), timeout=settings.max_call_seconds)
        except TimeoutError:
            logger.warning(f"[{session.stream_sid}] hit max duration, ending")
            session.end_reason = session.end_reason or "max_duration"
            await runner.cancel()

    guard = asyncio.create_task(guard_duration())
    try:
        await runner.run()
    finally:
        guard.cancel()
        # Read the transcript off the context whichever way the call ended.
        session.transcript = collect_transcript(context)
        logger.info(
            f"[{session.stream_sid}] finished ({session.end_reason}), "
            f"{len(session.transcript)} turns"
        )

    return session
