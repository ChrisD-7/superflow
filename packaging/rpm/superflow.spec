# Wraps the folder that packaging/build.sh prepared. Nothing is compiled here.
%global debug_package %{nil}
%global __os_install_post %{nil}
%global __brp_check_rpaths %{nil}

Name:           superflow
Version:        %{version}
Release:        1
Summary:        Private dictation and meeting notes for Linux
License:        LicenseRef-MITNC-1.0
URL:            https://github.com/ChrisD-7/superflow
ExclusiveArch:  x86_64
# SuperFlow brings its own Python. Only what it needs from the system is listed.
AutoReqProv:    no
Requires:       python3, python3-gobject, gtk4, pipewire-utils, pulseaudio-utils, libX11, libXext
Recommends:     (wl-clipboard or xclip)
Recommends:     (chromium or google-chrome-stable)

%description
SuperFlow turns speech into text in any app, and records and transcribes
meetings. Speech recognition runs on this computer: no account, no cloud,
no subscription. Speech models are downloaded at the first start.

%install
cp -a %{stage}/. %{buildroot}/

%post
udevadm control --reload-rules >/dev/null 2>&1 || :
udevadm trigger --name-match=uinput >/dev/null 2>&1 || :

%postun
udevadm control --reload-rules >/dev/null 2>&1 || :

%files
/opt/superflow
/usr/bin/superflow
/usr/share/applications/superflow.desktop
/usr/share/icons/hicolor/scalable/apps/superflow.svg
/usr/lib/udev/rules.d/60-superflow.rules
%license /usr/share/doc/superflow/copyright
