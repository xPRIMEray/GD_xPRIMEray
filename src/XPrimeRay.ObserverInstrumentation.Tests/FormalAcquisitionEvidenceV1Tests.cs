using System.Buffers.Binary;
using System.Text.Json;
using XPrimeRay.ObservationLayer;

namespace XPrimeRay.ObserverInstrumentation.Tests;

internal static class FormalAcquisitionEvidenceV1Tests
{
    private const string Sha = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";

    public static void Run()
    {
        FirstObservationIsKeptAndDivergenceIsCounted();
        ExportsRawTerminalPlanes();
        RefusesWithoutWriting();
    }

    private static Dictionary<string, string> Inputs(float far) => new()
    {
        ["far_for_sim"] = FormalConsumedTransportV1.F32(far),
        ["auto_range"] = FormalConsumedTransportV1.Bool(false)
    };

    private static void FirstObservationIsKeptAndDivergenceIsCounted()
    {
        var record = new FormalConsumedTransportV1();
        record.Observe(Inputs(4f), 2);
        record.Observe(Inputs(4f), 3);
        TestAssert.Equal(0, record.DivergentObservations, "equal observations");
        record.Observe(Inputs(10f), 1);
        TestAssert.Equal(1, record.DivergentObservations, "changed value is counted");
        TestAssert.Equal("f32:40800000", record.Inputs["far_for_sim"], "first value is kept as binary32 bits");
        TestAssert.Equal(3, record.Observations, "observations");
        TestAssert.Equal(6L, record.RowsDispatched, "rows");
    }

    private static FormalTransportObservationSnapshotV1 Snapshot(params int[] pixels)
    {
        var measured = pixels.Select(index => new FormalTransportPixelMeasurementV1(
            index, 7, 1, Pass1TransportTerminationV1.MaxDistance, RawTerminalFlagsV1.MaxDistanceReached, 4,
            BitConverter.SingleToUInt32Bits(4f), 0, 0u, BitConverter.SingleToUInt32Bits(4f),
            Array.Empty<int>(), Array.Empty<FormalTransportEventMeasurementV1>())).ToArray();
        return new FormalTransportObservationSnapshotV1(7, true, 0, 0, 0, 0, 0,
            Array.Empty<FormalTransportObservationPixelV1>(), new FormalTransportPixelMeasurementsV1(measured));
    }

    private static FormalAcquisitionEvidenceInputV1 Input(string path, FormalTransportObservationSnapshotV1 snapshot, bool observed = true)
    {
        var consumed = new FormalConsumedTransportV1();
        if (observed) consumed.Observe(Inputs(4f), 1);
        return new FormalAcquisitionEvidenceInputV1
        {
            OutputDirectory = path, FormalPolicySha256 = Sha, CanonicalQueryDatasetSha256 = Sha, TotalPixels = 2,
            Snapshot = snapshot, Consumed = consumed
        };
    }

    private static void ExportsRawTerminalPlanes()
    {
        string root = Path.Combine(Path.GetTempPath(), "xpr-evidence-" + Guid.NewGuid().ToString("N"));
        try
        {
            TestAssert.True(FormalAcquisitionEvidenceV1.TryWrite(Input(root, Snapshot(1, 0)), out string reason), reason);
            TestAssert.True(File.ReadAllBytes(Path.Combine(root, "termination.bin")).SequenceEqual(new byte[] { 2, 2 }), "raw termination");
            byte[] flags = File.ReadAllBytes(Path.Combine(root, "raw_terminal_flags.bin"));
            TestAssert.Equal(2u, BinaryPrimitives.ReadUInt32LittleEndian(flags.AsSpan(4, 4)), "raw flags");
            using JsonDocument doc = JsonDocument.Parse(File.ReadAllText(Path.Combine(root, "manifest.json")));
            TestAssert.Equal(7UL, doc.RootElement.GetProperty("capture_generation").GetUInt64(), "generation");
            TestAssert.Equal("f32:40800000", doc.RootElement.GetProperty("consumed").GetProperty("inputs").GetProperty("far_for_sim").GetString(), "consumed cap");
        }
        finally { if (Directory.Exists(root)) Directory.Delete(root, true); }
    }

    private static void RefusesWithoutWriting()
    {
        string root = Path.Combine(Path.GetTempPath(), "xpr-evidence-" + Guid.NewGuid().ToString("N"));
        TestAssert.True(!FormalAcquisitionEvidenceV1.TryWrite(Input(root, Snapshot(0)), out string missing), "missing pixel");
        TestAssert.Equal("evidence_pixels_missing", missing, "missing reason");
        TestAssert.True(!FormalAcquisitionEvidenceV1.TryWrite(Input(root, Snapshot(0, 5)), out _), "out of domain");
        TestAssert.True(!FormalAcquisitionEvidenceV1.TryWrite(Input(root, Snapshot(0, 1), observed: false), out string unobserved), "unobserved");
        TestAssert.Equal("consumed_transport_unobserved", unobserved, "unobserved reason");
        TestAssert.True(!Directory.Exists(root), "nothing written on refusal");
    }
}
