/*
 * Haas 許可テスト: which System Settings permission does macOS ask for when an app only wants to
 * send key input (CGRequestPostEventAccess), compared with full Accessibility?
 * Nothing is recorded, read or sent. The input test types the word 「テスト」 into the front app
 * 5 seconds after the button is pressed.
 *
 *   clang -fobjc-arc -framework Cocoa -framework ApplicationServices tools/permission_test.m -o ...
 */
#import <ApplicationServices/ApplicationServices.h>
#import <Cocoa/Cocoa.h>

@interface Tester : NSObject <NSWindowDelegate>
@property NSWindow *win;
@property NSTextField *post, *ax, *listen, *log;
@end

@implementation Tester
- (NSTextField *)label:(NSString *)s frame:(NSRect)r bold:(BOOL)b {
    NSTextField *t = [NSTextField wrappingLabelWithString:s];
    t.frame = r;
    t.font = b ? [NSFont boldSystemFontOfSize:13] : [NSFont systemFontOfSize:13];
    [self.win.contentView addSubview:t];
    return t;
}
- (void)button:(NSString *)title frame:(NSRect)r action:(SEL)a {
    NSButton *b = [NSButton buttonWithTitle:title target:self action:a];
    b.frame = r;
    [self.win.contentView addSubview:b];
}
- (void)build {
    self.win = [[NSWindow alloc] initWithContentRect:NSMakeRect(0, 0, 560, 400)
                                           styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskClosable
                                             backing:NSBackingStoreBuffered defer:NO];
    self.win.title = @"Haas 許可テスト";
    self.win.delegate = self;
    [self.win center];
    [self label:@"「キー入力を送る」だけの許可で済むかを確かめる試験用アプリです。録音も読み取りもしません。\n"
                 "① を押して、出てきた画面(名前・ボタン・警告の中身)を教えてください。"
          frame:NSMakeRect(20, 320, 520, 60) bold:NO];
    self.post = [self label:@"" frame:NSMakeRect(20, 280, 520, 20) bold:YES];
    self.listen = [self label:@"" frame:NSMakeRect(20, 255, 520, 20) bold:YES];
    self.ax = [self label:@"" frame:NSMakeRect(20, 230, 520, 20) bold:YES];
    [self button:@"① キー入力の許可を求める" frame:NSMakeRect(20, 180, 260, 32) action:@selector(askPost:)];
    [self button:@"② 入力監視の許可を求める" frame:NSMakeRect(290, 180, 250, 32) action:@selector(askListen:)];
    [self button:@"③ 文字入力を試す(5秒後に「テスト」と入力)" frame:NSMakeRect(20, 140, 520, 32)
          action:@selector(typeTest:)];
    self.log = [self label:@"" frame:NSMakeRect(20, 20, 520, 110) bold:NO];
    [self refresh:nil];
    [NSTimer scheduledTimerWithTimeInterval:1.0 target:self selector:@selector(refresh:) userInfo:nil repeats:YES];
    [NSApp activateIgnoringOtherApps:YES];
    [self.win makeKeyAndOrderFront:nil];
}
- (void)windowWillClose:(NSNotification *)n { [NSApp terminate:nil]; }
- (NSString *)mark:(BOOL)ok { return ok ? @"✓ 許可済み" : @"— まだ"; }
- (void)refresh:(id)t {
    self.post.stringValue = [NSString stringWithFormat:@"キー入力を送る:%@", [self mark:CGPreflightPostEventAccess()]];
    self.listen.stringValue = [NSString stringWithFormat:@"入力監視:%@", [self mark:CGPreflightListenEventAccess()]];
    self.ax.stringValue = [NSString stringWithFormat:@"アクセシビリティ(参考、求めません):%@", [self mark:AXIsProcessTrusted()]];
}
- (void)note:(NSString *)s {
    self.log.stringValue = [self.log.stringValue stringByAppendingFormat:@"%@\n", s];
}
- (void)askPost:(id)s {
    BOOL r = CGRequestPostEventAccess();
    [self note:[NSString stringWithFormat:@"① を押しました(結果:%@)。出た画面を教えてください。", r ? @"許可済み" : @"まだ"]];
}
- (void)askListen:(id)s {
    BOOL r = CGRequestListenEventAccess();
    [self note:[NSString stringWithFormat:@"② を押しました(結果:%@)。", r ? @"許可済み" : @"まだ"]];
}
- (void)typeTest:(id)s {
    [self note:@"5秒以内に、テキストエディットの書類をクリックしてください…"];
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 5 * NSEC_PER_SEC), dispatch_get_main_queue(), ^{
        UniChar chars[] = {0x30C6, 0x30B9, 0x30C8};  // テスト
        CGEventRef down = CGEventCreateKeyboardEvent(NULL, 0, true);
        CGEventRef up = CGEventCreateKeyboardEvent(NULL, 0, false);
        CGEventSetFlags(down, 0);
        CGEventSetFlags(up, 0);
        CGEventKeyboardSetUnicodeString(down, 3, chars);
        CGEventKeyboardSetUnicodeString(up, 3, chars);
        CGEventPost(kCGHIDEventTap, down);
        CGEventPost(kCGHIDEventTap, up);
        CFRelease(down);
        CFRelease(up);
        [self note:@"「テスト」を送りました。テキストエディットに入ったか教えてください。"];
    });
}
@end

int main(void) {
    @autoreleasepool {
        [NSApplication sharedApplication];
        [NSApp setActivationPolicy:NSApplicationActivationPolicyRegular];
        Tester *t = [Tester new];
        [t build];
        [NSApp run];
    }
    return 0;
}
