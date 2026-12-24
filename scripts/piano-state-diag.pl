
my $piano_diag_stage = 0;
sub piano_run_cmd {
    my ($label, $timeout_s, @cmd) = @_;
    my $pid = open(my $pipe, '-|');
    return unless defined $pid;
    if (!$pid) {
        open(STDERR, '>&', STDOUT) or exit 1;
        exec @cmd;
        exit 1;
    }
    my @lines;
    eval {
        local $SIG{ALRM} = sub { die "TIMEOUT\n"; };
        alarm $timeout_s;
        while (my $l = <$pipe>) {
            $l =~ s/[\r\n]+\z//;
            next if $l eq '' || $l =~ /^(?:Timestamp\s|Filtering the log data|Log\s+-\s+Default:|Activity\s+-)/;
            $l = substr($l, 0, 220) if length($l) > 220;
            push @lines, $l;
        }
        alarm 0;
    };
    if ($@) { kill 'KILL', $pid; }
    close $pipe;
    alarm 0;
    @lines = splice(@lines, -22) if @lines > 22;
    print "PIANO-DIAG [$label] lines=" . scalar(@lines) . "\n";
    for my $l (@lines) { print "  $l\n"; }
}
sub piano_diag_tick {
    my ($ws_pid, $running_ref) = @_;
    return if $running_ref->{Dock} && $running_ref->{Finder};
    my $up = int(clock_gettime(CLOCK_MONOTONIC));
    if ($piano_diag_stage == 0 && $up >= 135) {
        $piano_diag_stage = 1;
        piano_run_cmd('ioreg-disp', 8, '/bin/sh', '-c',
            "/usr/sbin/ioreg -rc NativeGopDisplay -d 1 | /usr/bin/grep -E 'NativeGopDisplay|frames-shown|IOMobileFramebuffer|DisplayAttributes|External|BuiltIn|hotPlug'; "
            . "/usr/sbin/ioreg -rc AppleParavirtGPU -d 1 | /usr/bin/grep -E 'AppleParavirtGPU|DisplayPortCount'; "
            . "/usr/sbin/ioreg -rc AGXAccelerator -d 1 | /usr/bin/grep -E 'AGXAccelerator|MetalPlugin|IOAccelerator'");
        piano_run_cmd('ps-gui', 5, '/bin/sh', '-c',
            "/bin/ps -Aww -o pid,ppid,stat,pcpu,etime,comm | /usr/bin/grep -E 'WindowServer|loginwindow|adreno|SecurityAgent|erhai|corebrightness'");
        piano_run_cmd('ws-log-1', 12, '/usr/bin/log', 'show', '--directory', '/private/var/db/diagnostics',
            '--last', '4m', '--process', 'WindowServer', '--info', '--no-pager', '--style', 'compact');
        piano_run_cmd('lw-log-1', 10, '/usr/bin/log', 'show', '--directory', '/private/var/db/diagnostics',
            '--last', '4m', '--process', 'loginwindow', '--info', '--no-pager', '--style', 'compact');
    } elsif ($piano_diag_stage == 1 && $up >= 160 && $ws_pid) {
        $piano_diag_stage = 2;
        my $has_agx = (`/usr/sbin/ioreg -rc AGXAccelerator -d 1 2>/dev/null` =~ /AGXAccelerator/) ? 1 : 0;
        my $frames = (`/usr/sbin/ioreg -rc NativeGopDisplay -d 1 2>/dev/null` =~ /"frames-shown"\s*=\s*(\d+)/) ? $1 : -1;
        print "PIANO-DIAG [kick-check] agx=$has_agx frames=$frames ws_pid=$ws_pid\n";
        if ($has_agx && $frames <= 0) {
            print "PIANO-DIAG [kick] sending SIGTERM to WindowServer pid=$ws_pid\n";
            kill 'TERM', $ws_pid;
        }
    } elsif ($piano_diag_stage == 2 && $up >= 200) {
        $piano_diag_stage = 3;
        piano_run_cmd('ws-log-2', 12, '/usr/bin/log', 'show', '--directory', '/private/var/db/diagnostics',
            '--last', '2m', '--process', 'WindowServer', '--info', '--no-pager', '--style', 'compact');
        piano_run_cmd('ioreg-frames-2', 5, '/bin/sh', '-c',
            "/usr/sbin/ioreg -rc NativeGopDisplay -d 1 | /usr/bin/grep -E 'NativeGopDisplay|frames-shown'");
    }
}
