module CoverTweaks.Core
import Codeware.*

public class CoverTweaksConfig extends ScriptableSystem {
  private let m_enabled: Bool = true;

  public func IsEnabled() -> Bool {
    return this.m_enabled;
  }
}

@wrapMethod(NPCStatesComponent)
protected cb func OnStateChanged(evt: ref<NPCStateSignal>) -> Bool {
  return wrappedMethod(evt);
}

public static func CoverTweaksLog(msg: String) -> Void {
  LogChannel(n"DEBUG", msg);
}
