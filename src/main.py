import rtmidi
import click
import time

@click.group()
def dev():
    pass

@dev.command()
def listen():
    import mido
    print(mido.get_input_names())
    start = time.time()
    mid = mido.MidiFile()
    track = mido.MidiTrack()
    track.append(mido.MetaMessage('set_tempo', tempo=mido.bpm2tempo(120)))
    mid.tracks.append(track)
    prev_time = start
    try:
        with mido.open_input() as inport:
            for msg in inport:
                now = time.time()
                dt_seconds = now - prev_time
                prev_time = now
                dt_ticks = mido.second2tick(dt_seconds, 480, mido.bpm2tempo(120))
                msg.time = dt_ticks
                print(round(dt_seconds*100)/100, msg.dict())
                track.append(msg)
    except KeyboardInterrupt:
        print("\nStopped.")
        mid.save("test.mid")


@click.group()
def feat():
    pass

@feat.command()
def record():
    midiin = rtmidi.MidiIn()
    ports = midiin.get_ports()
    print("Ports:", ports)

    if not ports:
        raise SystemExit("No MIDI input ports found.")

    midiin.open_port(0)
    print("Listening on:", ports[0])

    try:
        while True:
            msg = midiin.get_message()
            if msg:
                message, dt = msg
                print("Message:", message, "dt:", dt)
            time.sleep(0.01)
    except KeyboardInterrupt:
        midiin.close_port()
        print("\nStopped.")



cli = click.CommandCollection(sources=[dev, feat])

if __name__ == '__main__':
    cli()