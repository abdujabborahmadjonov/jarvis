"""Phone calls: Jarvis dials a contact through Twilio and talks via Deepgram's Voice Agent.

Pieces:
- contacts.py  name -> phone number book (data_dir/contacts.json)
- twilio.py    REST call placement + webhook signature check
- bridge.py    Twilio Media Stream <-> Deepgram Voice Agent audio bridge
- server.py    aiohttp app: TwiML, media WebSocket, status callbacks, internal call API
"""
