import Foundation
#if canImport(FoundationModels)
import FoundationModels

@main
struct VDNCExperiment050AppleAvailabilityProbe {
    static func main() async {
        let model = SystemLanguageModel.default
        var result: [String: Any] = [
            "provider_id": "apple.system-language-model",
            "adapter_id": "vdnc.adapter.apple-foundation-models/v2",
            "api_surface": "FoundationModels.SystemLanguageModel",
            "api_present": true,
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

        do {
            let data = try JSONSerialization.data(withJSONObject: result, options: [.sortedKeys])
            print(String(data: data, encoding: .utf8)!)
        } catch {
            print("{\"api_present\":true,\"probe_error\":\"json_serialization_failed\"}")
        }
    }
}
#else
print("{\"provider_id\":\"apple.system-language-model\",\"adapter_id\":\"vdnc.adapter.apple-foundation-models/v2\",\"api_present\":false,\"availability\":\"unavailable\",\"reason\":\"FoundationModels module unavailable\"}")
#endif
