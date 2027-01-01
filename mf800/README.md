# MF800 firmware customisations

Debian image for MF800 units with a JZ board (`jz01-45-v33`).

- Dashboard at http://192.168.4.1 (Wi-Fi) or http://192.168.5.1 (USB). Read-only. It does
  not listen on the mobile network and never shows the IMEI, ICCID or Wi-Fi password.
- Each router creates its own SSH keys and machine ID at first boot.
- The first login must set a new password. Root is locked.
- The root filesystem grows to fill the storage at first boot.
- Logs stay in memory (lost at restart) and access times are off, to reduce storage wear.

Change the hotspot name and password after the first login; the defaults are public:

    sudo nmcli connection modify hotspot 802-11-wireless.ssid "NAME" 802-11-wireless-security.psk "PASSWORD"
    sudo nmcli connection up hotspot

Not yet tested on a real device. Boot, Wi-Fi, mobile data and LEDs are unconfirmed.
