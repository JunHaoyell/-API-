#import <Cocoa/Cocoa.h>

@interface AppDelegate : NSObject <NSApplicationDelegate>
@property NSWindow *window;
@property NSTextField *input;
@property NSTextField *status;
@property NSTextField *result;
@property NSTask *daemon;
@property NSString *runtimePath;
@property NSString *dataRoot;
@end

@implementation AppDelegate
- (NSDictionary *)environment {
    NSMutableDictionary *env = [NSProcessInfo.processInfo.environment mutableCopy];
    env[@"PYTHONPATH"] = self.runtimePath;
    env[@"PYTHONHOME"] = [NSBundle.mainBundle.resourcePath stringByAppendingPathComponent:@"python"];
    env[@"PYTHONDONTWRITEBYTECODE"] = @"1";
    env[@"PYTHONNOUSERSITE"] = @"1";
    return env;
}
- (NSTask *)pythonTask:(NSArray<NSString *> *)arguments output:(NSPipe *)output {
    NSTask *task = [NSTask new];
    task.executableURL = [NSBundle.mainBundle.bundleURL URLByAppendingPathComponent:@"Contents/MacOS/python3"];
    task.arguments = arguments; task.currentDirectoryURL = [NSURL fileURLWithPath:self.runtimePath];
    task.environment = [self environment]; task.standardOutput = output ?: [NSPipe pipe]; task.standardError = [NSPipe pipe];
    return task;
}
- (void)applicationDidFinishLaunching:(NSNotification *)notification {
    self.runtimePath = [NSBundle.mainBundle.resourcePath stringByAppendingPathComponent:@"runtime"];
    self.dataRoot = NSProcessInfo.processInfo.environment[@"VDNC_PREVIEW_DATA_ROOT"] ?: [NSHomeDirectory() stringByAppendingPathComponent:@"Library/Application Support/VDNCPreview"];
    [NSFileManager.defaultManager createDirectoryAtPath:self.dataRoot withIntermediateDirectories:YES attributes:nil error:nil];
    self.daemon = [self pythonTask:@[@"-m", @"experiments.app_preview_daemon", @"--root", self.dataRoot, @"--parent-pid", [NSString stringWithFormat:@"%d", getpid()]] output:nil];
    [self.daemon launchAndReturnError:nil];

    self.window = [[NSWindow alloc] initWithContentRect:NSMakeRect(0,0,560,300) styleMask:(NSWindowStyleMaskTitled|NSWindowStyleMaskClosable|NSWindowStyleMaskMiniaturizable) backing:NSBackingStoreBuffered defer:NO];
    self.window.title = @"VDNC Neural Capability VM 预览"; [self.window center];
    NSTextField *title = [NSTextField labelWithString:@"本地神经能力验证"]; title.font = [NSFont boldSystemFontOfSize:22]; title.frame = NSMakeRect(28,242,504,30);
    NSTextField *help = [NSTextField wrappingLabelWithString:@"输入一句英文评论。结果由签名本地模型生成，通过 VM 验证后才显示。"]; help.frame = NSMakeRect(28,194,504,42);
    self.input = [NSTextField textFieldWithString:@"excellent helpful feedback"]; self.input.frame = NSMakeRect(28,150,504,30);
    NSButton *button = [NSButton buttonWithTitle:@"验证并运行" target:self action:@selector(analyze:)]; button.frame = NSMakeRect(28,105,140,32); button.bezelStyle = NSBezelStyleRounded;
    self.status = [NSTextField labelWithString:@"准备就绪"]; self.status.frame = NSMakeRect(185,111,347,24);
    self.result = [NSTextField labelWithString:@""]; self.result.font = [NSFont boldSystemFontOfSize:18]; self.result.frame = NSMakeRect(28,55,504,30);
    for (NSView *view in @[title,help,self.input,button,self.status,self.result]) [self.window.contentView addSubview:view];
    [self.window makeKeyAndOrderFront:nil]; [NSApp activateIgnoringOtherApps:YES];
}
- (void)analyze:(id)sender {
    NSString *text = [self.input.stringValue stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
    if (!text.length) { self.status.stringValue = @"请输入文本"; return; }
    self.status.stringValue = @"本地执行与验证中…"; self.result.stringValue = @"";
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0), ^{
        NSString *socketPath = [self.dataRoot stringByAppendingPathComponent:@"vdnc.sock"];
        for (NSInteger i=0;i<40 && ![NSFileManager.defaultManager fileExistsAtPath:socketPath];i++) [NSThread sleepForTimeInterval:0.1];
        NSPipe *pipe = [NSPipe pipe]; NSTask *task = [self pythonTask:@[@"-m",@"experiments.app_preview_client",@"--root",self.dataRoot,@"--text",text] output:pipe];
        NSError *error = nil; BOOL launched = [task launchAndReturnError:&error]; if (launched) [task waitUntilExit];
        NSData *data = [pipe.fileHandleForReading readDataToEndOfFile]; NSDictionary *record = launched ? [NSJSONSerialization JSONObjectWithData:data options:0 error:&error] : nil;
        NSString *label = record[@"result"][@"output"];
        dispatch_async(dispatch_get_main_queue(), ^{ if (label) { self.status.stringValue=@"VERIFIED · 本地完成"; self.result.stringValue=[label isEqualToString:@"positive"]?@"结果：正向":@"结果：负向"; } else self.status.stringValue=[NSString stringWithFormat:@"执行失败：%@",error.localizedDescription?:@"unknown"]; });
    });
}
- (void)applicationWillTerminate:(NSNotification *)notification { [self.daemon terminate]; }
@end

int main(int argc, const char *argv[]) { @autoreleasepool { NSApplication *app=NSApplication.sharedApplication; AppDelegate *delegate=[AppDelegate new]; app.delegate=delegate; [app run]; } return 0; }
