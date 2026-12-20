/*
 * Haas-onLinK.app launcher.
 *
 * Starts `<project>/.venv/bin/python -m haas_onlink` as a child process and waits for it.
 * The app stays the parent on purpose: macOS attributes the child's Accessibility, Input
 * Monitoring and Microphone use to this app ("Haas-onLinK"), not to Python or Terminal.
 *
 * - The project folder is fixed at build time (-DPROJECT_ROOT=...).
 * - Child stdout/stderr go to logs/console.log; stdin is /dev/null.
 * - SIGTERM/SIGINT/SIGHUP are forwarded to the child.
 * - Exit code 75 (first-run permission setup finished) starts the app again (at most 5 times).
 * - `Haas-onLinK --login-item status|on|off|settings`: "open at login" via SMAppService (the app's own
 *   registration must come from the app's main executable, so the Python side calls this).
 *   Prints enabled / disabled / requires_approval / not_found / error:<text>.
 * - Never fails silently: a start failure or abnormal exit shows a dialog.
 */
#import <Foundation/Foundation.h>
#import <ServiceManagement/ServiceManagement.h>
#include <CoreFoundation/CoreFoundation.h>
#include <mach-o/dyld.h>
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

#define RELAUNCH_EXIT_CODE 75
#define MAX_RELAUNCH 5

#ifndef PROJECT_ROOT
#error "build with -DPROJECT_ROOT=\"/path/to/Haas-onLinK-mac-app\""
#endif

extern char **environ;
static pid_t child = 0;

static void forward(int sig) {
    if (child > 0) kill(child, sig);
}

static int run_child(const char *python, const char *logpath, const char *logdir, char *msg, size_t msgsz);

static void alert(const char *msg) {
    CFStringRef title = CFSTR("Haas-onLinK");
    CFStringRef text = CFStringCreateWithCString(NULL, msg, kCFStringEncodingUTF8);
    CFOptionFlags response;
    CFUserNotificationDisplayAlert(0, kCFUserNotificationStopAlertLevel, NULL, NULL, NULL, title, text,
                                   CFSTR("OK"), NULL, NULL, &response);
    if (text) CFRelease(text);
}

static const char *status_name(SMAppServiceStatus st) {
    switch (st) {
        case SMAppServiceStatusEnabled: return "enabled";
        case SMAppServiceStatusRequiresApproval: return "requires_approval";
        case SMAppServiceStatusNotFound: return "not_found";
        default: return "disabled";
    }
}

static int login_item(const char *cmd) {
    @autoreleasepool {
        SMAppService *svc = [SMAppService mainAppService];
        NSError *err = nil;
        if (strcmp(cmd, "on") == 0) {
            if (![svc registerAndReturnError:&err]) {
                printf("error:%s\n", err.localizedDescription.UTF8String);
                return 1;
            }
        } else if (strcmp(cmd, "off") == 0) {
            if (![svc unregisterAndReturnError:&err]) {
                printf("error:%s\n", err.localizedDescription.UTF8String);
                return 1;
            }
        } else if (strcmp(cmd, "settings") == 0) {
            [SMAppService openSystemSettingsLoginItems];
        } else if (strcmp(cmd, "status") != 0) {
            printf("error:unknown command\n");
            return 2;
        }
        printf("%s\n", status_name(svc.status));
        return 0;
    }
}

int main(int argc, char **argv) {
    if (argc == 3 && strcmp(argv[1], "--login-item") == 0) return login_item(argv[2]);
    const char *root = PROJECT_ROOT;
    char python[4096], logdir[4096], logpath[4096], msg[8192];
    snprintf(python, sizeof python, "%s/.venv/bin/python", root);
    snprintf(logdir, sizeof logdir, "%s/logs", root);
    snprintf(logpath, sizeof logpath, "%s/console.log", logdir);

    if (access(python, X_OK) != 0) {
        snprintf(msg, sizeof msg,
                 "起動できませんでした。Python が見つかりません:\n%s\n\n"
                 "プロジェクトのフォルダ(%s)を移動・削除していないか確認してください。",
                 python, root);
        alert(msg);
        return 1;
    }
    mkdir(logdir, 0755);
    if (chdir(root) != 0) {
        snprintf(msg, sizeof msg, "プロジェクトのフォルダに入れませんでした:\n%s\n(%s)", root, strerror(errno));
        alert(msg);
        return 1;
    }

    setenv("HAAS_ONLINK_APP", "1", 1);
    char exe[4096];
    uint32_t exesz = sizeof exe;
    if (_NSGetExecutablePath(exe, &exesz) == 0) setenv("HAAS_ONLINK_APP_EXE", exe, 1);
    signal(SIGTERM, forward);
    signal(SIGINT, forward);
    signal(SIGHUP, forward);
    int code = 1;
    for (int run = 0; run <= MAX_RELAUNCH; run++) {
        code = run_child(python, logpath, logdir, msg, sizeof msg);
        if (code != RELAUNCH_EXIT_CODE) break;
    }
    return code == RELAUNCH_EXIT_CODE ? 0 : code;
}

static int run_child(const char *python, const char *logpath, const char *logdir, char *msg, size_t msgsz) {
    posix_spawn_file_actions_t fa;
    posix_spawn_file_actions_init(&fa);
    posix_spawn_file_actions_addopen(&fa, 0, "/dev/null", O_RDONLY, 0);
    posix_spawn_file_actions_addopen(&fa, 1, logpath, O_WRONLY | O_CREAT | O_APPEND, 0644);
    posix_spawn_file_actions_adddup2(&fa, 1, 2);

    char *argv[] = {(char *)python, "-m", "haas_onlink", NULL};
    int rc = posix_spawn(&child, python, &fa, NULL, argv, environ);
    posix_spawn_file_actions_destroy(&fa);
    if (rc != 0) {
        snprintf(msg, msgsz, "本体を起動できませんでした(%s)。\nログ: %s", strerror(rc), logdir);
        alert(msg);
        return 1;
    }

    int status = 0;
    while (waitpid(child, &status, 0) < 0) {
        if (errno != EINTR) {
            status = 0;
            break;
        }
    }
    if (WIFSIGNALED(status)) {
        int sig = WTERMSIG(status);
        if (sig != SIGTERM && sig != SIGINT && sig != SIGHUP) {
            snprintf(msg, msgsz, "Haas-onLinK が異常終了しました(シグナル %d)。\nログ: %s", sig, logdir);
            alert(msg);
        }
        return 128 + sig;
    }
    /* Exit codes 1/2 come with the app's own dialog (permissions, already running, startup error). */
    return WIFEXITED(status) ? WEXITSTATUS(status) : 1;
}
