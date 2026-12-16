// PL1's optional x64 .NET Framework host. No vendor references at build time.
// Binary stdin/stdout carry only numeric histograms and fit results.
using System;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Text;
using System.Threading;

internal static class IssHost
{
    private const int Magic = 0x31535349;
    private const string FitterLibrary = "ISS.Vista.Data.Analysis.LifetimeFit";
    private const string DataLibrary = "ISS.Vista.Data.Main";
    private static Type fitterType, seriesType, parametersType;

    private static Assembly Library(string folder, string name)
    {
        string path = Path.Combine(folder, name + ".dll");
        if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0)
            throw new IOException("Linked ISS assemblies are not supported.");
        if (!String.Equals(AssemblyName.GetAssemblyName(path).Name, name, StringComparison.OrdinalIgnoreCase))
            throw new InvalidDataException("Unexpected ISS assembly identity: " + name);
        Assembly library = Assembly.LoadFrom(path);
        if (!String.Equals(Path.GetFullPath(library.Location), path, StringComparison.OrdinalIgnoreCase))
            throw new InvalidDataException("ISS assembly was resolved outside the selected directory.");
        return library;
    }

    private static Type PublicType(Assembly library, string folder, string name, int slot)
    {
        Type result = library.GetType(name, false, false);
        if (result == null)
        {
            // The public signature may refer to a data type in a sibling
            // assembly. Only consult the five-argument public Fit method.
            foreach (MethodInfo method in fitterType.GetMethods(BindingFlags.Public | BindingFlags.Instance))
            {
                if (method.Name != "Fit") continue;
                ParameterInfo[] args = method.GetParameters();
                if (args.Length == 5 && args[slot].ParameterType.FullName == name)
                {
                    result = args[slot].ParameterType;
                    break;
                }
            }
        }
        if (result == null)
            result = Library(folder, DataLibrary).GetType(name, true, false);
        if (!result.IsPublic || !String.Equals(Path.GetDirectoryName(result.Assembly.Location),
                                               folder, StringComparison.OrdinalIgnoreCase))
            throw new InvalidDataException("Unexpected implementation of " + name);
        return result;
    }

    private static void WriteText(BinaryWriter output, string text)
    {
        byte[] bytes = Encoding.UTF8.GetBytes(text);
        output.Write(bytes.Length);
        output.Write(bytes);
    }

    private static double[] ReadValues(BinaryReader input, int count)
    {
        byte[] bytes = input.ReadBytes(checked(count * sizeof(double)));
        if (bytes.Length != count * sizeof(double)) throw new EndOfStreamException();
        double[] values = new double[count];
        Buffer.BlockCopy(bytes, 0, values, 0, bytes.Length);
        return values;
    }

    private static void WriteSlice(BinaryWriter output, double[] data, int start, int end)
    {
        if (data == null || end > data.Length)
            throw new InvalidDataException("ISS did not supply the full requested window.");
        byte[] bytes = new byte[(end-start)*sizeof(double)];
        Buffer.BlockCopy(data, start*sizeof(double), bytes, 0, bytes.Length);
        output.Write(bytes);
    }

    private static void FitOne(BinaryReader input, BinaryWriter output, double[] times,
                               int first, int end, int order, double lower, double upper, bool joint)
    {
        double background = input.ReadDouble();
        double[] seedTau = ReadValues(input, order);
        double[] seedAmp = ReadValues(input, order);
        double[] measured = ReadValues(input, times.Length);
        dynamic fitter = Activator.CreateInstance(fitterType);
        dynamic series = Activator.CreateInstance(seriesType);
        dynamic parameters = Activator.CreateInstance(parametersType, new object[] { order });
        fitter.SetIrfOrTailFitting(true);
        fitter.CreateExtraComponents(parameters.ExtraComponents);
        parameters.TauComponents.SetComponentCount(order);
        fitter.ResetExtraComponents(parameters.ExtraComponents);
        series.TimeChannel = (double[])times.Clone();
        series.Intensity = measured;
        series.IntensityModel = new double[times.Length];
        series.IntensityRes = new double[times.Length];
        series.Irf = new double[times.Length];
        foreach (dynamic extra in parameters.ExtraComponents)
        {
            extra.Value = 0.0f;
            extra.Constraint.IsFixed = true;
        }
        dynamic offset = parameters.ExtraComponents["Offset"];
        offset.Constraint.LowerLimit = 0.0;
        offset.Value = (float)background;
        offset.Constraint.IsFixed = !joint;
        int i = 0;
        foreach (dynamic component in parameters.TauComponents.Components)
        {
            if (i >= order) throw new InvalidDataException("Unexpected ISS component count.");
            component.Constraint.DecayTime.LowerLimit = lower;
            component.Constraint.DecayTime.UpperLimit = upper;
            component.Constraint.DecayTime.IsFixed = false;
            component.Constraint.Contribution.IsFixed = false;
            component.Value.DecayTime = (float)seedTau[i];
            component.Value.Amplitude = (float)seedAmp[i];
            i++;
        }
        if (i != order) throw new InvalidDataException("Missing ISS component.");

        // Public API includes the last time group. PL1 passes a half-open gate.
        dynamic outcome = fitter.Fit(series, first, end - 1, parameters, null);
        double[] values = new double[2 + 3*order];
        values[0] = (double)outcome.ChiSquare;
        values[1] = (double)offset.Value;
        i = 0;
        foreach (dynamic component in parameters.TauComponents.Components)
        {
            if (i >= order) throw new InvalidDataException("ISS changed the requested order.");
            values[2+i] = (double)component.Value.DecayTime;
            values[2+order+i] = (double)component.Value.Amplitude;
            values[2+2*order+i] = (double)component.Value.Fraction;
            i++;
        }
        if (i != order) throw new InvalidDataException("ISS changed the requested order.");
        WriteText(output, (string)outcome.StopReason.ToString());
        output.Write((int)outcome.IterationCount);
        WriteSlice(output, values, 0, values.Length);
        WriteSlice(output, (double[])series.IntensityModel, first, end);
        WriteSlice(output, (double[])series.IntensityRes, first, end);
    }

    private static int Main(string[] args)
    {
        Thread.CurrentThread.CurrentCulture = CultureInfo.InvariantCulture;
        var input = new BinaryReader(Console.OpenStandardInput());
        var output = new BinaryWriter(Console.OpenStandardOutput());
        Console.SetOut(TextWriter.Null);
        try
        {
            if (args.Length != 1 || !Environment.Is64BitProcess || !BitConverter.IsLittleEndian)
                throw new InvalidOperationException("A local x64 host and one ISS directory are required.");
            string folder = Path.GetFullPath(args[0]).TrimEnd(Path.DirectorySeparatorChar);
            if (!Path.IsPathRooted(folder) || folder.StartsWith(@"\\") ||
                (File.GetAttributes(folder) & FileAttributes.ReparsePoint) != 0)
                throw new IOException("Select a local ISS installation directory.");
            if (input.ReadInt32() != Magic) throw new InvalidDataException("Incompatible host protocol.");
            int groups = input.ReadInt32(), first = input.ReadInt32(), end = input.ReadInt32();
            int order = input.ReadInt32();
            double step = input.ReadDouble(), lower = input.ReadDouble(), upper = input.ReadDouble();
            bool joint = input.ReadBoolean();
            if (groups <= 0 || order < 1 || order > 3 || first < 0 || end > groups ||
                end-first <= 2*order+(joint ? 1 : 0)+1 || !(step > 0 && lower > 0 && upper > lower))
                throw new InvalidDataException("Invalid time grid, bounds or degrees of freedom.");
            var times = new double[groups];
            for (int j = 0; j < groups; j++) times[j] = j*step;
            Assembly library = Library(folder, FitterLibrary);
            fitterType = library.GetType("ISS.Vista.Data.Analysis.TDLifetimeFitter", true);
            seriesType = PublicType(library, folder, "ISS.Vista.Data.Analysis.TDLifetimeFitDataSeries", 0);
            parametersType = PublicType(library, folder, "ISS.Vista.Data.LifetimeDecayFitParameterSet", 3);
            output.Write(Magic);
            WriteText(output, library.GetName().Version.ToString());
            output.Flush();
            while (true)
            {
                int count = input.ReadInt32();
                if (count == 0) break;
                if (count < 0 || count > 1024) throw new InvalidDataException("Invalid batch length.");
                // Read the whole bounded request before replying. Blocking
                // anonymous pipes otherwise deadlock on large bidirectional rows.
                int bytes = checked(count * (1 + 2*order + groups) * sizeof(double));
                byte[] block = input.ReadBytes(bytes);
                if (block.Length != bytes) throw new EndOfStreamException();
                using (var rows = new BinaryReader(new MemoryStream(block, false)))
                    for (int j = 0; j < count; j++)
                        FitOne(rows, output, times, first, end, order, lower, upper, joint);
                output.Flush();
            }
            return 0;
        }
        catch (Exception error)
        {
            Exception root = error.GetBaseException();
            using (var errorStream = new StreamWriter(Console.OpenStandardError(), new UTF8Encoding(false)))
                errorStream.WriteLine(root.GetType().Name + ": " + root.Message);
            return 1;
        }
    }
}
