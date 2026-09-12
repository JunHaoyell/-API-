import Foundation
#if canImport(FoundationModels)
import FoundationModels
#endif

@main
struct VDNCExperiment050AppleAvailabilityProbe {
    static func emit(_ object: [String: Any]) {
        if let data = try? JSONSerialization.data(withJSONObject: object, options: [.sortedKeys]),
           let text = String(data: data, encoding: .utf8) {
            print(text)
        } else {
            print("{\"probe_error\":\"json_serialization_failed\"}")
        }
    }

    static func main() async {
        #if canImport(FoundationModels)
        if #available(macOS 26.0, *) {
            let model = SystemLanguageModel.default
            var result: [String: Any] = [
                "provider_id": "apple.system-language-model",
                "adapter_id": "vdnc.adapter.apple-foundation-models/v3",
                "api_surface": "FoundationModels.SystemLanguageModel",
                "api_present": true,
                "module_present": true,
                "runtime_api_eligible": true,
                "locality": "on_device",
                "capability_ids": ["neural.text.generate"],
                "input_modalities": ["text"],
                "output_modalities": ["text"],
                "availability_probe_only": true
            ]
            switch model.availability {
            case .available:
                result["availability"] = "available"
            case .unavailable(let reason):
                result["availability"] = "unavailable"
                result["unavailable_reason"] = String(describing: reason)
            }
            result["is_available"] = model.isAvailable
            emit(result)
        } else {
            emit([
                "provider_id": "apple.system-language-model",
                "adapter_id": "vdnc.adapter.apple-foundation-models/v3",
                "api_present": false,
                "module_present": true,
                "runtime_api_eligible": false,
                "availability": "os_version_unsupported",
                "reason": "FoundationModels requires macOS 26.0+"
            ])
        }
        #else
        emit([
            "provider_id": "apple.system-language-model",
            "adapter_id": "vdnc.adapter.apple-foundation-models/v3",
            "api_present": false,
            "module_present": false,
            "runtime_api_eligible": false,
            "availability": "sdk_module_unavailable",
            "reason": "FoundationModels module unavailable in selected SDK/toolchain"
        ])
        #endif
    }
}
