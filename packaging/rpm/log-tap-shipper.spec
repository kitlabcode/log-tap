Name:           log-tap-shipper
%global debug_package %{nil}
Version:        %{version}
Release:        1%{?dist}
Summary:        Config-driven log shipper for log-tap
License:        MIT
URL:            https://github.com/kitlabcode/log-tap
Source0:        log-tap-shipper-%{version}.tar.gz

BuildArch:      %{rpm_arch}
BuildRequires:  systemd-rpm-macros
Requires:       python3.11
Requires:       systemd

%description
Tails configured log files and sends batched events to a central log-tap
receiver over QUIC.

%prep
%setup -q

%build

%install
install -d %{buildroot}/opt/log-tap/shipper
install -d %{buildroot}/opt/log-tap/bin
install -d %{buildroot}/opt/log-tap/share
install -d %{buildroot}/usr/bin
install -d %{buildroot}/etc/log-tap
install -d %{buildroot}/usr/lib/systemd/system

install -m 0644 shipper/*.py %{buildroot}/opt/log-tap/shipper/
install -m 0755 log-tap-quic-send %{buildroot}/opt/log-tap/bin/
install -m 0755 shipper/bin/log-tap-shipper %{buildroot}/opt/log-tap/bin/
install -m 0755 shipper/bin/log-tap-setup %{buildroot}/usr/bin/
install -m 0644 shipper/shipper.toml.example %{buildroot}/opt/log-tap/share/
install -m 0640 shipper/shipper.toml.example \
  %{buildroot}/etc/log-tap/shipper.toml
install -m 0644 shipper/log-tap-shipper.service \
  %{buildroot}/usr/lib/systemd/system/log-tap-shipper.service
install -d %{buildroot}%{_licensedir}/%{name}
install -m 0644 LICENSE %{buildroot}%{_licensedir}/%{name}/LICENSE

%post
%systemd_post log-tap-shipper.service

%preun
%systemd_preun log-tap-shipper.service

%postun
%systemd_postun_with_restart log-tap-shipper.service

%files
%license %{_licensedir}/%{name}/LICENSE
/opt/log-tap/shipper
/opt/log-tap/bin
/opt/log-tap/share
/usr/bin/log-tap-setup
/usr/lib/systemd/system/log-tap-shipper.service
%config(noreplace) %attr(0640,root,root) /etc/log-tap/shipper.toml

%changelog
* Mon Dec 07 2026 log-tap maintainers - %{version}-1
- Initial systemd shipper package
