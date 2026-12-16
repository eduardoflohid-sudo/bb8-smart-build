# BB-8 smart build

An interactive 3D model of a Sphero BB-8 (model R001) turned into a smart, AI-powered robot. Everything new goes **inside**, and the outside stays stock.

**[Open the 3D model](https://eduardoflohid-sudo.github.io/bb8-smart-build/)**

- Spin it, look through the shell, or explode it, and click any part to see what it does.
- Switch between **Plan A** (all new parts in the head, heavy parts low) and **Plan B** (battery and speaker in the ball, power sent up through the shell to the head).
- Play the planned behaviors: follow me, be cute, find my stuff, read it to me.

New parts: XIAO ESP32S3 Sense (camera + microphone + Wi-Fi), MAX98357A amplifier, micro speaker and a small LiPo. A computer runs the "brain": speech recognition, Claude for vision, and Bluetooth control of the stock ball.

Built with [three.js](https://threejs.org). It's a single `index.html` with no build step.
