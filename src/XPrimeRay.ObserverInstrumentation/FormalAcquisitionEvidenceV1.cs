#nullable enable

using System.Buffers.Binary;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using XPrimeRay.ObservationLayer;

namespace XPrimeRay.ObserverInstrumentation;

/// <summary>
/// The transport inputs a Formal acquisition actually handed to its pass-1 dispatches. One record per acquisition:
/// the first observation is kept, and any later observation that differs is counted rather than replacing it.
/// </summary>
public sealed class FormalConsumedTransportV1
{
    public const string SchemaId = "xprimeray.formal-consumed-transport.v1";

    private readonly SortedDictionary<string, string> _inputs = new(StringComparer.Ordinal);

    public int Observations { get; private set; }
    public int DivergentObservations { get; private set; }
    public long RowsDispatched { get; private set; }
    public IReadOnlyDictionary<string, string> Inputs => _inputs;

    public static string F32(float value) => "f32:" + BitConverter.SingleToUInt32Bits(value).ToString("x8");
    public static string I32(long value) => "i:" + value.ToString(System.Globalization.CultureInfo.InvariantCulture);
    public static string Bool(bool value) => value ? "b:true" : "b:false";
    public static string Text(string? value) => "s:" + (value ?? string.Empty);

    public void Observe(IReadOnlyDictionary<string, string> inputs, int rows)
    {
        if (rows <= 0) throw new ArgumentOutOfRangeException(nameof(rows));
        if (inputs.Count == 0) throw new ArgumentException("No consumed inputs.", nameof(inputs));
        if (Observations == 0)
        {
            foreach ((string key, string value) in inputs) _inputs[key] = value;
        }
        else if (inputs.Count != _inputs.Count ||
                 inputs.Any(pair => !_inputs.TryGetValue(pair.Key, out string? first) || first != pair.Value))
        {
            DivergentObservations++;
        }
        Observations++;
        RowsDispatched += rows;
    }
}

public sealed class FormalAcquisitionEvidenceInputV1
{
    public required string OutputDirectory { get; init; }
    public required string FormalPolicySha256 { get; init; }
    public required string CanonicalQueryDatasetSha256 { get; init; }
    public required int TotalPixels { get; init; }
    public required FormalTransportObservationSnapshotV1 Snapshot { get; init; }
    public required FormalConsumedTransportV1 Consumed { get; init; }
}

/// <summary>
/// Read-only export of the sealed consumed inputs and the raw per-pixel terminal reason. It refuses, writing nothing,
/// unless the evidence covers every pixel of one capture generation.
/// </summary>
public static class FormalAcquisitionEvidenceV1
{
    public const string SchemaId = "xprimeray.formal-acquisition-evidence.v1";

    public static bool TryWrite(FormalAcquisitionEvidenceInputV1 input, out string reason)
    {
        reason = string.Empty;
        int total = input.TotalPixels;
        if (total <= 0 || string.IsNullOrWhiteSpace(input.OutputDirectory)) { reason = "evidence_input_invalid"; return false; }
        if (input.Consumed.Observations <= 0) { reason = "consumed_transport_unobserved"; return false; }
        if (!input.Snapshot.RecorderEnabled || input.Snapshot.Measurements is null) { reason = "recorder_measurements_unavailable"; return false; }

        var termination = new byte[total];
        var flags = new byte[checked(total * 4)];
        var steps = new byte[checked(total * 4)];
        var traveled = new byte[checked(total * 4)];
        var seen = new bool[total];
        foreach (FormalTransportPixelMeasurementV1 pixel in input.Snapshot.Measurements.Pixels)
        {
            int index = pixel.PixelIndex;
            if ((uint)index >= (uint)total || seen[index]) { reason = "evidence_pixel_domain_mismatch"; return false; }
            if (pixel.CaptureGeneration != input.Snapshot.CaptureGeneration) { reason = "evidence_generation_mismatch"; return false; }
            seen[index] = true;
            termination[index] = (byte)pixel.Termination;
            BinaryPrimitives.WriteUInt32LittleEndian(flags.AsSpan(index * 4, 4), (uint)pixel.RawTerminalFlags);
            BinaryPrimitives.WriteInt32LittleEndian(steps.AsSpan(index * 4, 4), pixel.StepsIntegrated);
            BinaryPrimitives.WriteUInt32LittleEndian(traveled.AsSpan(index * 4, 4), pixel.TraveledBits);
        }
        if (seen.Any(present => !present)) { reason = "evidence_pixels_missing"; return false; }

        var artifacts = new SortedDictionary<string, byte[]>(StringComparer.Ordinal)
        {
            ["termination.bin"] = termination,
            ["raw_terminal_flags.bin"] = flags,
            ["terminal_steps.bin"] = steps,
            ["terminal_traveled_bits.bin"] = traveled
        };
        var manifest = new Dictionary<string, object>
        {
            ["schema"] = SchemaId,
            ["capture_generation"] = input.Snapshot.CaptureGeneration,
            ["formal_policy_sha256"] = input.FormalPolicySha256,
            ["canonical_query_dataset_sha256"] = input.CanonicalQueryDatasetSha256,
            ["total_pixels"] = total,
            ["consumed"] = new Dictionary<string, object>
            {
                ["schema"] = FormalConsumedTransportV1.SchemaId,
                ["inputs"] = input.Consumed.Inputs,
                ["observations"] = input.Consumed.Observations,
                ["divergent_observations"] = input.Consumed.DivergentObservations,
                ["rows_dispatched"] = input.Consumed.RowsDispatched
            },
            ["artifacts"] = artifacts.ToDictionary(entry => entry.Key, entry => (object)new Dictionary<string, object>
            {
                ["bytes"] = entry.Value.Length,
                ["sha256"] = Convert.ToHexString(SHA256.HashData(entry.Value)).ToLowerInvariant()
            })
        };

        Directory.CreateDirectory(input.OutputDirectory);
        foreach ((string name, byte[] bytes) in artifacts) File.WriteAllBytes(Path.Combine(input.OutputDirectory, name), bytes);
        File.WriteAllText(Path.Combine(input.OutputDirectory, "manifest.json"), JsonSerializer.Serialize(manifest), new UTF8Encoding(false));
        return true;
    }
}
