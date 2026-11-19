// The PC running tether is the admin: it sets up the camera and changes settings. Every other device only views.
const admin = { on: false, settings: null, addresses: [], autoOpened: false, edited: false, poll: 0, qr: null };
