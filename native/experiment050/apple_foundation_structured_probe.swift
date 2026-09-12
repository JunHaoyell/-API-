import Foundation
#if canImport(FoundationModels)
import FoundationModels
#endif

#if canImport(FoundationModels)
@available(macOS 26.0, *)
@Generable
struct VDNCStructuredChallenge {
    var value: Int
}
#endif

@main
struct VDNCExperiment050AppleStructuredProbe {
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
                "api_present": true,
                "structured_api_present": true,
                "challenge_executed": false,
                "challenge_passed": false,
                "semantic_profile_id": "vdnc.text.generate.structured.v1"
            ]

            guard model.isAvailable else {
                result["availability"] = "unavailable"
                if case .unavailable(let reason) = model.availability {
                    result["unavailable_reason"] = String(describing: reason)
                }
                emit(result)
                return
            }

            result["availability"] = "available"
            do {
                let session = LanguageModelSession()
                let response = try await session.respond(
                    to: "Return a structured object whose integer value is exactly 7.",
                    generating: VDNCStructuredChallenge.self
                )
                result["challenge_executed"] = true
                result["challenge_value"] = response.content.value
                result["challenge_passed"] = (response.content.value == 7)
            } catch {
                result["challenge_executed"] = true
                result["challenge_error"] = String(describing: error)
            }
            emit(result)
        } else {
            emit([
                "api_present": false,
                "structured_api_present": false,
                "availability": "os_version_unsupported",
                "reason": "FoundationModels requires macOS 26.0+"
            ])
        }
        #else
        emit([
            "api_present": false,
            "structured_api_present": false,
            "availability": "sdk_module_unavailable",
            "reason": "FoundationModels module unavailable in selected SDK/toolchain"
        ])
        #endif
    }
}
